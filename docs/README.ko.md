# VDB

**에이전트가 실행할 수 있는 변경을 업무 규칙으로 정의하고 검증하는 임베디드 데이터베이스입니다.**

[English](../README.md) · [설치](install.md) · [모델 작성](model.md) · [CLI](cli.md) · [기여 방법](../CONTRIBUTING.md) · [MIT](../LICENSE)

재고가 여섯 개인데 에이전트가 일곱 개를 출고하려 합니다. 다른 에이전트도 같은 재고를 변경할 수 있다면, 어느 시점의 수량을 믿어야 할까요?

VDB에서는 데이터와 함께 `ship`이라는 출고 연산을 정의합니다. 모델을 컴파일할 때 재고 총량이 보존되고 출고 기록만큼만 차감되는지 증명합니다. 실제 요청이 들어오면 쓰기 권한을 확보한 뒤 현재 재고를 확인합니다. 수량이 부족하면 재고와 출고 기록 모두 바뀌지 않습니다.

Rust 라이브러리 또는 JSON Lines CLI로 실행할 수 있습니다. 모델, 데이터, 재사용할 검증 결과는 하나의 redb 파일에 저장됩니다.

## 직접 실행하기

[GitHub Releases](https://github.com/chuckgu/vdb/releases/latest)에서 내 컴퓨터에 맞는 파일을 받으세요. Z3와 예제 5개가 포함되어 있어 Rust, Python, Z3를 따로 설치할 필요가 없습니다.

| 운영체제 | Intel · AMD (x86-64) | Apple Silicon · ARM64 |
| --- | --- | --- |
| macOS 15+ | [vdb-macos-x86_64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-macos-x86_64.tar.gz) | [vdb-macos-arm64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-macos-arm64.tar.gz) |
| Linux | [vdb-linux-x86_64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-linux-x86_64.tar.gz) | [vdb-linux-arm64.tar.gz](https://github.com/chuckgu/vdb/releases/latest/download/vdb-linux-arm64.tar.gz) |
| Windows | [vdb-windows-x86_64.zip](https://github.com/chuckgu/vdb/releases/latest/download/vdb-windows-x86_64.zip) | [vdb-windows-arm64.zip](https://github.com/chuckgu/vdb/releases/latest/download/vdb-windows-arm64.zip) |

[체크섬과 지원 환경](install.md)을 확인하고 압축을 모두 푸세요. `vdb`와 `z3`가 함께 있는 폴더에서 터미널을 열고 실행합니다.

```sh
# macOS, Linux
./vdb demo shop.redb
```

```powershell
# Windows PowerShell
.\vdb.exe demo shop.redb
```

데모는 재고 10개 중 4개를 출고합니다. 이어서 7개를 더 요청하면 `inStock` 조건에 걸려 거절됩니다. DB를 닫았다가 다시 열고 감사한 결과입니다.

```json
{"ok":true,"value":{"file":"shop.redb","shipped":4,"rejected":7,"condition":"inStock","available":6,"revision":2,"reopened":true}}
```

**v0.1.0 배포본**에서 같은 출고를 두 번 취소해 봅니다. 아래는 macOS와 Linux용 명령입니다. [Windows PowerShell용 명령](install.md#return-a-shipment-in-powershell)도 제공합니다.

```sh
./vdb vdl-open shop.redb <<'JSONL'
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"run","action":"returnGoods","args":{"key":1,"sku":1}}
{"op":"read","table":"Stock"}
JSONL
```

첫 번째 요청으로 재고가 10개로 돌아옵니다. 두 번째 요청은 `onlyOnce` 조건에서 거절됩니다. 마지막 조회에서 실제 저장된 재고를 확인할 수 있습니다. 데모를 다시 실행할 때는 새 파일명을 사용합니다.

### main의 호출자 권한 검증

[현재 소스 빌드](install.md#build-from-source)에는 5개 예제의 모든 액션에 역할별 권한이 적용됩니다. 이 빌드로 만든 데모 DB에서는 아래 명령으로 세션을 열고 위와 같은 JSON Lines를 입력하세요.

```sh
echo '{"id":7,"role":"shipping"}' > shipping.json
vdb vdl-open shop.redb --caller-file shipping.json
```

`shipping`은 출고·반품을 처리할 수 있고, 입고인 `restock`은 `receiving`만 실행할 수 있습니다. 인사 모델에서 승인할 때는 휴가 신청 키만 보냅니다. VDB가 승인자를 호출자 ID로 고정하고 본인 신청이면 거절합니다. 인증, 역할 부여와 파일 관리는 호스트가 담당합니다. 에이전트에게 실행 옵션이나 호출자 파일을 변경할 권한을 주면 이 보호가 무력화됩니다.

5개 도메인의 역할과 액션 62개 조합을 DB를 열기 전에 검사해 28개를 허용하고 34개를 거절했습니다. 업무·범위 조건은 165개 중 114개를 컴파일 시점에 증명했습니다. [검증 방법과 결과](verification.md#caller-and-role-coverage)와 [실행 예제](access.md)를 확인하세요. 기존 DB의 모델은 자동으로 변경되지 않습니다.

### 업무 규칙을 바꾸기 전에

현재 소스 빌드에서는 닫힌 DB와 변경할 전체 VDL 모델을 비교할 수 있습니다.

```sh
vdb vdl-preflight warehouse.redb proposed.json
vdb vdl-preflight warehouse.redb proposed.json --full
```

안전재고를 3개로 정하면 기존 출고 액션이 그 조건을 보장하는지, 이미 3개 미만인 품목은 무엇인지 함께 볼 수 있습니다. `value.status`가 `blocked`이면 컴파일 오류나 데이터 위반이 있습니다. `review`는 변경된 액션이나 권한 등을 검토해야 한다는 뜻입니다. 명령은 데이터와 증명을 수정하지 않습니다.

[물류 예제](preflight.md) · [5개 도메인의 변경안과 증명 재사용 결과](verification.md#rule-change-preflight)

## 어디까지 증명할 수 있나요?

[물류 모델](../examples/domains/logistics.json)의 `conserved`는 모든 품목에 대해 `initial == available + outbound`를 선언합니다. 압축을 푼 폴더에서 `./vdb compile examples/domains/logistics.json`을 실행하면 각 조건을 어디에서 확인하는지 볼 수 있습니다.

| 조건 | 검증 방법 |
| --- | --- |
| 출고량과 재고 차감량이 같다 | 모델 컴파일 시 증명 |
| 가용 재고가 음수가 되지 않는다 | `inStock`을 만족한다는 전제로 증명 |
| 이 품목의 현재 재고가 충분하다 | 거래를 실행할 때 검사 |

[예약](../examples/domains/reservation.json), [인사](../examples/domains/hr.json), [의료 기록](../examples/domains/health.json), [물류](../examples/domains/logistics.json), [멀티테넌트 SaaS](../examples/domains/saas.json) 예제를 제공합니다. [모델 작성 가이드](model.md)와 [Rust 연동 예제](embedding.md)에서 시작할 수 있습니다.

## 현재 범위와 참여 방법

개발자 프리뷰 단계입니다. 정수, 참조, 그룹별 합계, 이름이 있는 트랜잭션을 지원합니다. 여러 스레드가 하나의 Store를 공유하며 redb는 쓰기를 직렬화합니다. 사용자 인증과 파일 접근 제어는 호스트가 담당합니다. SQL 서버와 자동 스키마 마이그레이션은 제공하지 않습니다. 선언한 규칙이 사용자 의도를 충분히 표현하는지는 모델 작성자가 확인해야 합니다.

재현 가능한 업무 규칙이나 반례, 오류 메시지 개선을 환영합니다. [기여 가이드](../CONTRIBUTING.md)에서 시작하세요.

## 검증 결과 확인하기

기본 Rust 테스트는 5개 도메인의 거래 72건을 증명 저장 정책별로 실행합니다. 잘못된 모델 10개가 컴파일 단계에서 거절되는지도 확인합니다. 작은 모델에서는 모든 입력에 대한 기대 결과를 직접 계산해 컴파일러가 제시한 반례와 실제 커밋 결과를 대조합니다.

소스 저장소에서 Rust와 Z3를 준비하고 실행하세요.

```sh
cargo test --workspace --locked
```

[전수 검사 범위](verification.md) · [Rust 벤치마크와 보고서 생성](../research/benchmarks/README.md) · [초기 설계와 아카이브](../research/README.md)
