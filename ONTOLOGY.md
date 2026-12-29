# VDB 온톨로지 컴파일러

[업무 정의](examples/ontology.json) · [JSONL 세션](examples/ontology.jsonl) · [생성된 계획](results/ontology-plan.json) · [회차별 보고서](results/ontology.html) · [측정 원본](results/ontology.json) · [컴파일러](vdb/ontology.py) · [테스트](tests/test_ontology.py)

**에이전트가 선언한 개념·관계·조건이 곧 DB의 실행 규칙이 된다.** 새 DB를 만들 때 입력하는 파일은 [ontology.json](examples/ontology.json) 하나다. 테이블 이름이나 증명 경로를 따로 등록할 필요가 없다. 데이터는 컴파일이 끝난 뒤 공급한다. 기존 DB에서 업무 정의를 변경할 때는 [온톨로지 변경 검증](EVOLUTION.md)을 사용한다.

## 한 번 실행해 보기

Python 3.12와 Linux 기준이다. 병렬 실험은 C++17 컴파일러가 필요하다.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m vdb --ontology examples/ontology.json < examples/ontology.jsonl
```

예제의 여섯 번째 요청은 의도적으로 준비금을 9,999원까지 내린다. 응답은 `invariant` 오류이며 위반 목록에 `backing`과 `covered`가 들어간다. 다음 요청은 직전 유효 상태인 10,150원의 준비금으로 검증한다.

```python
import json
from pathlib import Path
from vdb import Database, DBError

model = json.loads(Path("examples/ontology.json").read_text())
data = json.loads(Path("examples/ontology.jsonl").read_text().splitlines()[1])["data"]
with Database(ontology=model) as db:
    plan = db.ontology_plan()
    assert plan["derived"]["covered"]["premises"] == ["backing", "books"]
    db.seed(data)
    db.transact("pay", "order-1", 1, 2, 500)
    db.run("edit_Reserve_amount", {"targetId": 1, "newValue": 10150})

    # 사용자가 선언하지 않은 파생 조건을 후속 쿼리의 입력 계약으로 사용한다.
    db.prepare("quote", {
        "from": "#via_books_buffer",
        "select": {"margin": "Reserve_amount - Account_balance"},
        "ensures": ["new_margin >= 100"]
    }, strict=True)
    result = db.run("quote", profile=True)
    assert result["rows"] == [{"margin": 150}]
    assert result["profile"]["hits"] == [0]

    try:
        db.run("edit_Reserve_amount", {"targetId": 1, "newValue": 9999})
    except DBError as error:
        assert error.error["violations"] == ["backing", "covered"]
    else:
        raise AssertionError("준비금 부족을 허용함")
    assert db.run("quote")["snapshot"] == result["snapshot"]
    db.run("edit_Reserve_amount", {"targetId": 1, "newValue": 10099})
    assert not db.proof_values(["via_books_buffer"])["values"]["via_books_buffer"]
    try:
        db.run("quote")
    except DBError as error:
        assert error.error["code"] == "fact_false"
    else:
        raise AssertionError("만료된 전제를 사용함")
```

`strict=True`에서 결과가 100원 이상이라는 조건은 컴파일 시점에 증명한다. 실행 시점에는 입력 전제가 현재도 참인지 확인한다. 여유액 99원은 허용되는 상태지만 그 상태로는 위 쿼리를 실행할 수 없다.

## 선언과 생성 결과

| 에이전트의 선언 | 컴파일러가 생성하는 것 | 실행 시 처리 |
|---|---|---|
| `concepts`의 Customer, Account, Claim, Reserve | 개념별 테이블, 양수 기본 키 `id`, 개념별 ID 단위, 정수 속성의 단위·범위 | 입력의 형태, 타입, 범위와 키 중복 검사 |
| `owner` 관계 | Account에 필수 필드 `owner`와 CustomerId 타입을 추가 | 고객 키의 존재를 조회한다. ID 변경과 삭제가 없고 송금은 소유자를 바꾸지 않는다. |
| `available` 조건 | `held <= balance` 행 제약, 송금 후에도 이를 만족하기 위한 조건 | 최초 입력 시 모든 행을 검사한다. 송금할 때는 실제 출금 가능액을 확인한다. |
| `pay` 관계 | 양수 금액 타입, 두 계좌에 대한 동시 대입과 보존 증명, 병렬 실행 허가 | 요청 식별자, 계좌 존재·구별, 입력, 실행 순서 및 충돌 검사 |
| 합계 조건 5개 | 합계 3종, 기본 조건 3개, 파생 조건 4개, 반증 경로 3개 | 합계 변화와 증명 근거가 달라진 부분만 갱신 |
| 송금 원장 이외의 속성 | `edit_Claim_amount`, `edit_Reserve_amount` 등 수정 계획 | ID로 행을 찾아 변경 후보를 만들고 필수 조건 위반 시 쓰기 전체 거절 |

`each`와 `assert`의 조합은 각 행의 규칙이다. 집계식의 `assert`는 모든 공개 상태에서 참이어야 한다. `observe`는 거짓도 허용하며 현재 값을 근거와 함께 제공한다. 이 선택은 업무 정책이다. 예제에서는 준비금이 채무와 같아도 허용하고, 그보다 낮아지는 쓰기는 거절한다.

### 합계와 증명 경로

계좌 잔액 합계를 A, 고객에 대한 채무 합계를 C, 준비금 합계를 R이라고 하자. 각 합계는 원본 속성과 단위를 보존한다. 아래 표의 마지막 두 조건은 업무 파일에 없으며 컴파일러가 등식으로 도출했다.

| 이름 | 의미 | 분류 | 참을 보장하는 근거 |
|---|---|---|---|
| books | A = C | 필수 | 기본 비교 |
| backing | R ≥ C | 필수 | 기본 비교 |
| cushion | R ≥ C + 200 | 관찰 | 기본 비교 |
| covered | R ≥ A | 필수 | backing, books |
| buffer | R ≥ C + 100 | 관찰 | cushion |
| via_books_buffer | R ≥ A + 100 | 자동 도출 | books, buffer |
| via_books_cushion | R ≥ A + 200 | 자동 도출 | books, cushion |

```mermaid
flowchart LR
  A["계좌 합계"] --> books
  C["채무 합계"] --> books
  C --> backing
  R["준비금 합계"] --> backing
  C --> cushion
  R --> cushion
  books --> covered
  backing --> covered
  cushion --> buffer
  books --> via_books_buffer
  buffer --> via_books_buffer
  books --> via_books_cushion
  cushion --> via_books_cushion
```

컴파일러가 먼저 필수 조건끼리, 그다음 관찰 조건까지 포함해 중복을 찾는다. 후보 전제들이 함께 성립할 수 있는지 검사하고, 전제들이 참이면서 결론이 거짓인 경우가 불가능한지 Z3로 판정한다. 전제를 하나씩 빼며 충분한 부분집합을 찾고 결론당 최대 네 경로를 탐색한다. 단순한 필수 합계 등식은 다른 비교식에 한 번씩 대입해 추가 후보를 만든다. [증명 그래프](vdb/proofs.py)가 생성한 경로를 다시 검사하고 위상 순서로 등록한다. 모든 논리적 귀결을 열거하거나 최소 비용의 그래프를 찾는다는 보장은 없다.

부정 방향은 따로 증명한다. 예를 들어 books가 참이고 backing이 거짓이면 covered도 거짓이다. 반면 cushion이 거짓이어도 여유액은 150원일 수 있다. 이때 buffer는 기존 합계 두 개로 직접 비교한다. 근거가 없는 동안에는 합계가 바뀔 때마다 다시 평가한다. cushion이 참으로 돌아오면 함의를 재사용한다.

## 컴파일과 실행의 경계

1. **DB 생성** — [컴파일러](vdb/ontology.py)가 제한된 정수식을 검사하고 물리 스키마와 계획을 만든다. 행의 가능성과 합계식의 모순을 일부 판정한다. 실제 데이터가 모든 제약을 충족한다는 보장은 초기 검사에서 얻는다. 예제의 생성된 송금 조건은 사전 조건 4개와 사후 조건 7개다. 사전 조건 3개와 사후 조건 7개를 증명했다. 남은 조건은 `src_held <= src_balance - amount`다. 이 10/11은 송금 계획 내부의 조건 수에 한정한다.
2. **초기화** — `seed`가 모든 테이블을 한 번에 받아 키·행·참조를 검증한다. 중복되는 합계는 한 번만 읽고 기본 증명과 파생 증명을 완성한다. 순환 참조도 완성된 후보에서 확인한다. 실패 시 빈 상태로 되돌려 재시도할 수 있다. 초기화 전에는 업무 조회와 쓰기가 잠긴다.
3. **송금** — 송금 의미는 한 속성에서 출금과 입금을 같은 금액으로 수행하는 연산으로 제한한다. 기존 [거래 검증기](vdb/transactions.py)가 두 키만 수정하며 범위와 행 규칙을 유지함을 증명한다. [합계 검증기](vdb/totals.py)는 해당 두 키의 기여분 변화가 상쇄됨을 확인한다. 이를 초기 합계에 반복 적용한다. 네이티브 경로는 가용액 검사와 생성된 조건의 동치까지 증명했을 때 선택할 수 있다.
4. **기타 쓰기** — [저장 엔진](vdb/engine.py)의 공통 커밋 경로가 참조, 변경 키의 이전·이후 기여분과 영향을 받는 조건을 계산한다. 후보 증명을 검사해 모든 필수 조건을 만족할 때만 데이터와 증명을 함께 공개한다. 직접 작성한 쿼리와 추가 입력에도 적용한다. 준비금 수정 계획은 대상 행을 찾으려 준비금 테이블 1,000행을 검색하며, 합계 유지에는 변경된 한 행만 사용한다.
5. **조회와 재시작** — `ontology_plan()`으로 계획을, `proof_graph()`로 현재 근거를, `proof_values([...])`로 같은 리비전의 판정을 얻는다. `proof_graph(format="jsonld")`로 그래프를 내보낼 수 있다. `Database(path=..., ontology=model)`은 정의와 스키마, 데이터, 합계, 그래프, 영수증을 `vdb/3` 파일로 저장한다. `Database(path=...)`로 열면 규칙을 다시 컴파일하고 행·참조·영수증·저장된 증명을 대조한다. 파일 방식에서는 Python 커밋 경로를 쓴다. 기존 스키마 방식과 vdb/1, vdb/2 파일은 계속 지원한다.

## 100만 계좌 실험

[실험 코드](bench_ontology.py)는 업무 파일 외에 어떤 스키마·거래 계획·증명 경로도 등록하지 않는다. 초기 데이터는 고객 1만 명, 계좌 100만 개, 채무 1행, 준비금 1,000행이다. 계좌당 잔액은 1,000원이며 보류액은 0~19원이다. 계좌와 채무 총액은 각각 10억 원, 최초 준비금은 10억 300원이다.

- 64개 파티션의 인메모리 원장에서 8개 송금 스트림이 각각 1,024건씩 24회 실행한다. 모든 계좌와 4,096개 계좌에 집중한 접근을 번갈아 사용한다. 일부 요청은 의도적으로 과다 출금을 시도한다.
- 별도 준비금 쓰기는 8개 스트림이 모두 진입한 시점에 제출한다. 실험용 장벽은 진입 시점만 맞춘다. 엔진이 진행 중인 송금들을 마친 뒤 준비금 변경을 검사하고 공개한다. 각 송금은 개별 커밋이다. 24회 모두 실제 송금 커밋 구간이 겹쳤고 최대 6개가 동시에 관측됐다. 준비금 쓰기가 송금 중간에 공개되는 실행은 다루지 않았다.
- 준비금 여유액 제안은 250, 210, 150, 120, 30, 0, −1, −80, −10, 10, 180, 300원 순서로 두 번 반복한다. 에이전트들은 각 회차 전후에 조건 7개와 리비전을 함께 확인한다. 총 384번의 조회에서 이전 상태와 새 상태가 섞인 경우는 없었다.
- DB 생성 직후부터 Z3 검사 호출 시 실패하게 한다. 실행 중 기본 합계의 전체 스캔과 네이티브 전체 복사도 금지한다. 대조군은 매회 공개된 원본 행에서 서로 다른 합계 세 개를 한 번씩 독립적으로 재계산한다. 종료 후에는 영수증 전체를 재생하고 별도로 C++ 원장 전체를 읽는다.

| 검사 | 관측 결과 |
|---|---:|
| DB 생성 및 컴파일 | 151.53 ms |
| 초기 데이터 생성 및 seed | 2.72초 |
| 초기 계좌 행 규칙 / 소유자 참조 검사 | 각각 1,000,000건 |
| 초기 합계 기여분 읽기 | 1,001,001건 |
| 송금 요청 / 커밋 / 거절 | 196,608 / 194,870 / 1,738건 |
| 송금으로 인한 합계 기여분 재계산 / 합계 조건 재평가 / 파생 노드 방문 | 0 / 0 / 0건 |
| 송금 후 조회용 사본의 변경 키 동기화 | 회차별 합계 241,562건 |
| 준비금 변경 반영 / 거절 | 18 / 6건 |
| 준비금 후보에서 기본 비교 / 파생 노드 방문 / 파생식 직접 계산 | 48 / 34 / 18회 |
| 전체 재계산과 일치 | 24회 모두 |
| 영수증 재생 중 최저 잔액 / 최종 최저 잔액 | 14원 / 17원 |
| 초기 총액 / 최종 총액 | 1,000,000,000원 / 1,000,000,000원 |

준비금 후보 하나마다 backing과 cushion 두 기본 조건에서 각각 이전·이후 기여분을 계산해 총 4번 읽는다. 후보 24개에서 96번이다. 파생 조건 4개를 매번 직접 판정하면 96회가 필요하다. 실제로는 **62회는 방문을 생략했고, 16회는 함의나 반증을 썼으며, 18회만 직접 계산**했다. 거절된 후보에서 수행한 직접 계산 6회도 포함한다. 후보를 폐기한 경우 그 결과는 다음 조회에 남지 않는다.

같은 리비전에서 조건 7개를 읽은 시간의 중앙값은 전체 재계산 **54.49 ms**, 저장된 증명 조회 **32.90 µs**였다. 24회 동안 합계 원본 읽기는 각각 24,024,024행과 0행이다. 조회 시간을 잴 때 두 방식의 순서를 매회 바꿨다. 이 수치는 동기화·커밋·증명 유지가 끝난 뒤의 조회 비용이다. 전체 시스템의 처리량 개선율은 측정하지 않았다.

## 적용 범위와 재현

지원하는 온톨로지는 명시적인 단위와 정수 속성, 필수 다대일 관계와 그 역방향, 원장별 한 속성의 보존 이동, 행 비교와 전역 SUM의 선형 비교다. 금액은 원 단위 정수로 처리한다. 기본 필드의 범위는 signed 64비트 이내이고 원장 개시 총액 상한은 2⁶³−1이다. 합계 조건은 최대 32개이며 산술은 덧셈과 뺄셈을 지원한다. 식과 식별자는 기존 [IR](vdb/model.py)의 길이 및 문법 제한을 따른다. 생성한 이름이 충돌하면 컴파일을 거절한다.

업무 정의의 의미가 현실과 일치하는지는 작성자가 책임진다. 예컨대 입력된 준비금이 은행에 실제 존재하는지, 채무가 고객별로 정확히 배분됐는지는 이 모델이 검증하지 않는다. 임의의 자연어 규칙, 범용 OWL 추론, 고객별 그룹 불변조건 자동 합성, 다대다 관계, 삭제와 연쇄 변경, 여러 테이블을 함께 수정하는 일반 거래, 분산 장애 복구는 지원 범위 밖이다.

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python bench_ontology.py --check
.venv/bin/python bench_ontology.py --accounts 2000 --cycles 1 --batch 16 --output /tmp/ontology-smoke.json
.venv/bin/python bench_ontology.py
.venv/bin/python report_ontology.py
```

`--check`는 저장된 회차별 자료와 합계, 판정, 커밋 수를 대조한다. 기본 실험은 [측정 원본](results/ontology.json)을 다시 생성한다. 마지막 명령은 그 결과로 [보고서](results/ontology.html)와 [생성 계획](results/ontology-plan.json)을 만든다. CPU 배정과 스레드 순서에 따라 시간, 동시성, 거절 건수와 최저 잔액은 바뀔 수 있다.
