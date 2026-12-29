# VDB Core 0.1 · Rust와 redb로 만든 독립 실행형 DB

[측정 결과와 복구 내역](results/core.html) · [Rust 코어](../../crates/vdb-core/src/lib.rs) · [저장 엔진 연결부](../../crates/vdb-core/src/store.rs) · [물류 스키마](../../examples/core/inventory.json) · [실행 예제](../../examples/core/inventory.jsonl) · [테스트](../../crates/vdb-core/tests/core.rs)

Rust 라이브러리와 단일 실행 파일 `vdb`를 추가했다. 프로세스가 redb 파일을 직접 소유한다. Python이나 별도 DB 서버 없이 데이터베이스를 만들고, 표준 입출력으로 JSONL 요청을 받아 저장·조회·갱신·삭제할 수 있다. [기존 Python 구현](../pilot/vdb/engine.py)과 [VDL](../pilot/vdl/__init__.py)은 그대로 참조용으로 유지했다.

이 문서는 정수 테이블, 키, 행 조건, 외래 키, 품목별 합계 등식과 원자적 커밋을 다룬다. 이후 추가된 [Rust VDL 검증 컴파일러](RUST_VDL.md)는 전용 파일 형식과 명령을 사용한다. [증명 저장과 의존성 그래프](RUST_PROOFS.md)는 VDL 모드에서 제공한다. 자연어 목적 검증, 범용 SQL과 네트워크 리스너는 아직 Rust 코어에 포함되지 않는다.

## 1. 실행

Linux x86-64 배포판에는 `vdb`, `inventory.redb`, 새 DB를 만들 예제 파일이 들어 있다. 압축을 풀고 그 디렉터리에서 바로 실행할 수 있다.

```bash
./vdb --version
./vdb audit inventory.redb
printf '%s\n' '{"op":"get","table":"Stock","key":1}' | ./vdb open inventory.redb
```

소스에서 빌드하려면 Rust 1.90 이상으로 저장소 루트에서 실행한다. 기본 빌드 위치는 `target/release/vdb`다. 기존 파일은 `init`으로 덮어쓸 수 없다.

```bash
cargo build --release --locked
target/release/vdb init demo.redb examples/core/inventory.json
target/release/vdb open demo.redb < examples/core/inventory.jsonl
target/release/vdb audit demo.redb
```

마지막 명령은 새 프로세스에서 파일을 연다. 예제의 최종 버전은 2이고 재고 2행과 출고 1행이 있다. 별도로 제공하는 큰 샘플 DB는 재고 1,000행과 출고 10,000행이다.

### 원자적 출고

새로 만든 `demo.redb`에 위 예제를 실행한 뒤 다음 명령으로 출고를 한 건 더 추가할 수 있다. 재고와 출고 기록의 변경 순서에 상관없이 마지막 상태의 합계가 맞아야 커밋된다.

```bash
target/release/vdb open demo.redb <<'JSON'
{"op":"txn","expected_revision":2,"changes":[{"op":"update","table":"Stock","key":1,"add":{"available":-3,"outbound":3}},{"op":"insert","table":"Shipment","row":{"id":1002,"sku":1,"qty":3}}]}
{"op":"get","table":"Stock","key":1}
{"op":"txn","changes":[{"op":"delete","table":"Shipment","key":1002}]}
{"op":"audit"}
JSON
```

첫 트랜잭션은 버전 3으로 저장되며 상품 1의 가용 수량은 90개, 출고량은 10개다. 세 번째 요청은 해당 출고 기록만 지우려고 하므로 `sum` 오류로 거절된다. 마지막 검사는 버전 3, 재고 2행, 출고 2행, 참조 2건을 반환한다.

### JSONL 명령

`vdb open FILE`은 한 줄에 한 JSON 객체를 받는다. 성공은 `{"ok":true,"value":...}`, 실패는 `{"ok":false,"error":{"code":...,"message":...}}` 형태다. 개별 요청 오류는 다음 줄의 처리를 막지 않는다. 시작 오류는 표준 오류에 쓰고 0이 아닌 코드로 종료한다.

| 명령 | 인자 및 동작 |
|---|---|
| `describe` | 파일에 저장된 스키마와 현재 버전 |
| `get` | `table`, `key`로 한 행 조회. 없으면 `row`는 null |
| `scan` | `table`, `from`, `through`, `limit`으로 양 끝을 포함한 키 범위를 오름차순으로 조회 |
| `records` | `table`의 모든 행을 키 순으로 반환 |
| `ingest` | `table`, `rows`를 한 번에 삽입 |
| `txn` | `changes` 배열을 한 번에 적용. 각 항목은 `insert`, `update`, `delete` 중 하나 |
| `begin`, `stage`, `commit`, `rollback` | 여러 줄에 걸친 트랜잭션. `stage`마다 `changes`를 전달 |
| `audit` | 현재 커밋된 스냅샷에서 전체 무결성과 SHA-256 확인 |

`insert`는 `table`과 완전한 `row`, `delete`는 `table`과 `key`를 받는다. `update`는 `table`, `key`와 함께 값 교체용 `set` 또는 증감용 `add`를 받는다. 두 연산에 같은 필드를 넣거나 기본 키를 바꿀 수 없다. 식과 쓰기에 실수나 불리언을 정수로 넘길 수 없다. 중복 JSON 키도 거절한다.

`ingest`, `txn`, `begin`에 `expected_revision`을 지정하면 쓰기 트랜잭션을 획득한 다음 해당 버전을 비교한다. 버전이 다르면 `stale`이다. 커밋에 성공할 때만 버전이 1 증가한다. 명시적으로 연 트랜잭션은 오류, EOF 또는 롤백 시 전부 폐기된다. 그 사이 조회는 마지막 커밋을 읽는다. 한 프로세스에서 열어 둔 쓰기 트랜잭션이 다른 쓰기를 막을 수 있으므로 신속하게 종료해야 한다.

## 2. 저장과 무결성

[스키마 컴파일러](../../crates/vdb-core/src/schema.rs)가 기존 [계좌 스키마](../pilot/examples/schema.json)의 `types`, `fields`, `key`, `checks`를 지원한다. 이름과 단위, 부호 있는 64비트 정수 범위, 필드 참조, 덧셈·뺄셈·괄호를 쓴 비교식을 검사한다. 타입별 범위와 행 조건은 각 변경에서 검사한다. 덧셈 갱신은 오버플로를 거절하고, 조건의 중간 계산은 128비트 정수를 사용한다. 스키마의 모든 조건이 동시에 만족 가능한지 증명하는 기능은 없다.

추가된 `references`는 참조 필드의 타입과 대상 키의 타입이 같은지 확인한다. `sums`는 자식의 외래 키별 합계가 대응하는 부모의 값과 같은지 검사한다. 합계가 없는 그룹의 값은 0이다. 예제는 다음 두 규칙을 함께 유지한다.

```text
Stock.initial == Stock.available + Stock.outbound
SUM(Shipment.qty GROUP BY Shipment.sku) == Stock.outbound
```

- **커밋** 시 변경 전후의 각 행이 참조 개수와 그룹별 합계에 기여한 차이만 누적한다. 변경된 각 그룹에서 자식 합계의 증감과 부모 값의 증감이 같아야 한다. 전체 총액만 맞고 상품별 합계가 틀려도 거절한다. 행 조건은 변경마다, 외래 키와 그룹 합계는 최종 상태에서 확인한다.
- **저장** 시 redb의 같은 쓰기 트랜잭션 안에서 행, 역참조 개수, 테이블별 행 수, 버전을 갱신한다. 파일에 형식 표식과 스키마도 저장한다. 기본 키 인덱스는 테이블 번호와 정수 키의 쌍이며 값은 정렬된 필드 순서의 64비트 리틀 엔디언 정수다. 커밋은 `Durability::Immediate`를 명시한다.
- **재시작** 시 redb의 파일 무결성 확인 옵션을 켜고 저장한 스키마를 컴파일한다. 모든 행을 다시 읽어 길이, 키, 타입과 행 조건, 참조, 역참조 개수, 그룹 합계, 행 수를 대조한다. 논리적 불일치는 열기 오류다. 이 전체 검사는 데이터 크기에 따라 느려질 수 있다.
- **감사** 결과의 SHA-256은 형식, 정규화된 스키마, 버전과 키 순서의 행을 재계산한 값이다. 전후 상태를 비교하는 용도다. 별도로 서명하거나 외부에 고정한 값이 없으므로 악의적인 변경을 인증하지 않는다.
- **동시성**은 redb의 단일 쓰기 트랜잭션과 다중 스냅샷 읽기를 사용한다. CLI는 기본 단일 소유자 모드다. Rust 라이브러리에서 여러 스레드가 하나의 `Core`를 공유할 수 있다. 네트워크 다중 접속이나 다중 쓰기 병렬 커밋은 포함하지 않았다.

## 3. 재시작·강제 종료 실험

[실험 코드](check_recovery.py) · [회차별 복구 결과](results/core_recovery.json)

독립 프로세스가 합성 물류 데이터를 실제 redb 파일에 저장했다. 정상 종료 후 다시 열어 재고 1,000행과 출고 10,000행 전부를 별도로 계산한 값과 비교했다. 초기에 1,000,000개였고 가용 수량 960,006개와 출고량 39,994개의 합이 일치했다. 품목별 합계와 참조 10,000건, 버전 2와 감사 체크섬도 일치했다.

별도 실험에서는 한 트랜잭션마다 출고 500건과 재고 변경 500건을 준비했다. 각 단계에서 운영체제의 SIGKILL로 프로세스를 종료하고 새 프로세스가 파일을 열었다. 매번 모든 행과 메타데이터를 대조했다.

| 종료 시점 | 횟수 | 이전 상태 | 새 상태 | 부분 반영 |
|---|---:|---:|---:|---:|
| 변경 준비 완료 후 커밋 요청 전 | 5 | 5 | 0 | 0 |
| 커밋 성공 응답 직후 | 5 | 0 | 5 | 0 |
| 커밋 요청 전송 후 응답 미확인 | 10 | 4 | 6 | 0 |

응답을 기다리지 않은 10회는 전송 후 대기 설정을 0~50 ms로 바꿨다. 커밋 내부의 특정 명령에서 중단됐음을 보장하지 않는다. 이전 상태와 새 상태의 비율은 실행마다 달라질 수 있다. 응답을 잃었을 때는 버전과 업무 키를 확인한 뒤 재시도한다. 자동으로 중복 요청을 제거하지 않는다. 이 실험은 전원 차단, 매체 손상이나 전체 운영체제 장애까지 검증하지 않는다.

## 4. 기존 방식과의 처리량 비교

[측정 코드](bench_core.py) · [5회 표본과 파일 크기](results/core.json)

직전 VDL 실행기는 메모리 전용이므로 영속성을 지원하는 기존 Python VDB 파일 모드를 대조군으로 사용했다. 두 방식에 같은 계좌 스키마와 합성 데이터를 제공했다. 아래 수치는 초당 처리한 행 수의 중앙값이다. 100행 단위와 일괄 적재 수치는 초당 트랜잭션 수와 다르다.

| 작업 | 초기 행 | 요청 × 행 | Python | Rust + redb | 처리량 비율 |
|---|---:|---:|---:|---:|---:|
| 단건 추가 | 0 | 200 × 1 | 312.9 | 2,098.4 | 6.71배 |
| 단건 추가 | 5,000 | 100 × 1 | 39.7 | 2,016.1 | 50.74배 |
| 묶음 추가 | 0 | 100 × 100 | 4,187.4 | 102,147.0 | 24.39배 |
| 전체 일괄 적재 | 0 | 1 × 10,000 | 128,102.3 | 304,409.0 | 2.38배 |
| 키 지정 갱신 | 5,000 | 100 × 1 | 32.8 | 930.8 | 28.40배 |
| 키 지정 조회 | 5,000 | 500 × 1 | 1,582.6 | 28,476.0 | 17.99배 |
| 전체 조회 | 10,000 | 10 × 10,000 | 1,006,896.6 | 3,464,309.5 | 3.44배 |

### 해석과 비교 조건

- Linux x86-64 공유 개발 환경, Rust 1.101.0 릴리스 빌드, redb 5.0.1, Python 3.12.14를 사용했다. 각 작업은 새 파일로 시작해 실행 순서를 교대하며 각 5회 측정했다. **7가지 작업 × 2개 구현 × 5회** 모두 프로세스를 종료하고 파일에서 복구한 전 행과 버전이 예상값과 같았다.
- 같은 로컬 파일 시스템에서 매번 JSONL 요청 하나를 보낸 후 응답 전체를 받는 방식이다. 서버의 JSON 해석·응답 직렬화와 파이프 왕복은 포함한다. 클라이언트 요청 구성, 응답 해석, 시작, 초기 적재, 쿼리 준비, 재시작과 결과 검증은 제외했다. 실행할 때마다 파일 시스템 캐시를 비우지 않았다.
- Python은 매 커밋마다 전체 JSON 스냅샷을 임시 파일에 기록하고 파일 동기화, 교체, 디렉터리 동기화를 수행한다. Rust는 redb의 페이지 단위 변경과 즉시 내구성 커밋을 사용한다. Python에서 키 조회·갱신은 기존 공개 API의 준비된 필터 쿼리이며 Rust는 기본 키 인덱스에 직접 접근한다. 언어, 저장 구조, 접근 경로가 함께 달라진 결과다.
- 100행씩 추가한 경우 Rust의 초당 처리량은 약 73,292~142,955행으로 변동했다. 단일 환경의 측정값이며 고정 배율을 보장하지 않는다. 이 작업의 첫 회 파일 크기는 Python 약 378 KiB, Rust 544 KiB였다. 작은 DB에서는 redb의 고정 비용으로 파일이 더 클 수 있다.
- 계좌 벤치마크와 물류 무결성 실험은 별도다. 처리량 표에 VDL/Z3 검증이나 품목별 출고 등식 검사 비용이 포함된 것으로 해석할 수 없다.

## 5. 재현

```bash
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --release --locked
cargo build --release --locked
python3 -m venv .venv
.venv/bin/python -m pip install -r research/pilot/requirements.txt
.venv/bin/python research/benchmarks/check_recovery.py --check
.venv/bin/python research/benchmarks/bench_core.py --check
```

`--check`는 저장한 결과와 재실행한 논리적 결과를 비교한다. 시간과 종료 경합의 실제 승패는 일치할 필요가 없다. 새 샘플 파일과 성능 보고서를 생성하려면 다음을 실행한다.

```bash
.venv/bin/python research/benchmarks/check_recovery.py --sample inventory.redb
.venv/bin/python research/benchmarks/bench_core.py --repeats 5
.venv/bin/python research/benchmarks/report_core.py
```

Rust [통합 테스트](../../crates/vdb-core/tests/core.rs)는 롤백, 잘못된 입력과 오버플로, 부분 반영 방지, 잘못된 그룹, 동시 변경, 스냅샷 읽기, 손상된 논리 상태의 개방 거절, 세션 오류와 EOF를 다룬다. 기존 Python 파일과 새 redb 파일은 서로 다른 저장 형식이다. 원본 파일을 새 코어로 직접 열거나 자동 변환하지 않는다.
