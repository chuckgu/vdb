# 업무 맥락 변경과 선택적 재검증

[변경 전파 경로와 비교 결과](results/context_graph.html) · [원자료와 시간 표본](results/context_graph.json) · [변경 예제](examples/context_graph.py) · [그래프와 갱신 코드](vdb/context_graph.py) · [비교 실험](bench_context_graph.py) · [회귀 테스트](tests/test_context_graph.py)

[업무 맥락 검증](CONTEXT.md)에서 사용한 역할, 정책, 보고서, 이전 답변을 [증명 그래프](PROOFS.md)에 연결했다. 예를 들어 분석팀에 배송 기준 매출 규칙이 새로 생기면 이전 매출 답변을 재사용할 근거가 사라질 수 있다. 같은 사용자의 상품별 재고 조회에는 매출 규칙이 관여하지 않으므로 재고 계획은 그대로 실행할 수 있다.

**다섯 가지 변경에서 기존 실행 계획 295건 중 271건을 재사용했다.** 전체 재검증과 비교하면 변경 때문에 새로 생긴 질문이 31건에서 3건으로 줄었다. 최종 목적은 합성 사례 375건 모두 두 방식에서 같았고, 지정한 정답과도 일치했다.

## 변경을 미리 확인하고 적용하기

```python
from examples.context_graph import actor, model, scenarios, seed
from vdb import Database

with Database(ontology=model) as db:
    sales = actor("kim", "pricing")
    stock = actor("kim", "allocation")
    db.prepare_request("sales", "이번 달 배송 매출", [10,20], context=sales)
    db.prepare_request("stock", "상품별 재고", context=stock)
    seed(db)
    before = db.run("stock")
    graph = db.proof_graph()["context"]
    assert "answer:cohortRevenue" in graph["nodes"]["decision:sales"]["premises"]

    change = scenarios()["newPolicy"]
    v = graph["revision"]
    preview = db.update_context(change, expected_version=v, dry_run=True)
    assert preview["answers"] == ["cohortRevenue"]
    assert preview["plans"] == ["sales"]
    assert "sales" in db.describe()["plans"]

    result = db.update_context(change, expected_version=v)
    assert result["revision"] == v + 1
    assert db.describe()["plans"] == ["stock"]
    assert db.run("stock") == before
    pending = db.resolve_request("이번 달 배송 매출", [10,20], context=sales)
    assert pending["status"] == "clarify"
    assert pending["question"] == "매출을 어떤 기준으로 집계할까요?"
```

`db.proof_graph()["context"]`는 현재 업무 맥락 버전, 노드별 직접 전제와 유효 구간, 최근 변경의 영향을 보여 준다. 전체 그래프는 `db.proof_graph("jsonld")`로도 내보낼 수 있다. 업무 맥락 그래프는 행을 적재하기 전부터 확인할 수 있다.

`db.update_context(changes, expected_version, mode="incremental", dry_run=False)`는 기존 업무 온톨로지의 네 영역을 변경한다. `users`, `roles`, `policies`, `reports` 각각에 이름과 완전한 새 레코드를 넣는다. 레코드를 지우려면 그 이름에 `None`을 지정한다. 상위 영역을 생략하면 유지한다. 여러 변경은 한 번에 검증하고 반영한다. 사용자 답변은 별도 `record_request`와 `forget_request`에서만 관리한다.

아래 예시는 JSONL로 정책 변경의 영향을 확인한다. `python -m vdb --ontology examples/context_ontology.json`에서 한 줄로 보낼 수 있다.

```json
{"op":"update_context","expected_version":1,"dry_run":true,"changes":{"policies":{"dispatchBasis":{"organization":"market","roles":["analysis"],"topic":"매출","goals":["shippedSales","shippedByOrderDay"],"mode":"default","valid":[40,90]}}}}
```

## 의존성 전파 규칙

| 변경 근거 | 추적하는 범위 | 사용 방식 |
|---|---|---|
| 사용자 역할 배정 | 해당 사용자 | 소속 조직과 역할 집합을 바꾸면 그 사용자에게 묶인 답변과 결정을 무효화한다. |
| 역할의 기본값 | 역할과 업무 주제 | 분석 역할의 재고 기준이 달라져도 같은 역할의 매출 기준은 유지한다. |
| 조직 정책 | 정책 이름, 조직, 역할 또는 조직 전체, 주제, 적용 기간 | 이전 범위와 새 범위를 모두 검사한다. 적용할 규칙이 없었다는 사실도 전제로 기록한다. |
| 보고서 | 보고서 이름, 목적과 쿼리 | 지표나 쿼리가 바뀌면 해당 보고서의 동등성을 다시 증명한다. 적용 기간만 바뀌면 쿼리 증명을 재사용하고 연결된 결정을 무효화한다. |
| 이전 답변 | 사용자, 업무, 보고서, 후보, 기간, 그룹과 대상 | 실제로 의존한 계획과 새 답변이 적용될 수 있는 계획을 찾는다. 사용자 동의 없는 관찰은 선택 근거가 되지 않는다. |

예시의 전파 경로는 다음과 같다.

```text
lookup:market:analysis:매출
  └─ answer:cohortRevenue
       └─ decision:sales
            └─ plan:sales
```

기존 정책 이름만 기록하면 새 규칙의 추가를 놓친다. 각 결정은 담당 조직·역할·주제에 대한 정책 조회에도 의존한다. 새 규칙이 추가되면 이 조회를 전제로 삼았던 결정과 답변을 찾는다. 규칙의 적용 조직이나 대상 역할이 바뀌면 이전 대상과 새 대상이 모두 검토된다. 승인된 답변은 승인일부터 만료일 직전까지 보수적으로 확인한다. 설치된 결정은 컴파일 당시의 기준일을 사용한다.

전제가 바뀌면 같은 결과를 다시 얻을 수 있는 계획도 재검증 대상에 들어간다. 예를 들어 명시적 요청이 바뀐 기본값보다 우선할 때 최종 목적은 같아도 그 판단 근거는 다시 확인한다. 증명 단위의 안전한 재사용이며 가능한 최소 무효화 집합을 보장하지 않는다.

### 안전한 갱신과 저장

- 현재 업무 맥락 버전이 `expected_version`과 다르면 `stale`로 거절한다. 맥락 버전은 업무 행의 스냅샷 번호와 독립적이다. `dry_run=True`는 검사 결과만 돌려준다. 동일한 변경은 `unchanged`다.
- 검증, 파일 교체, 그래프와 계획 교체는 DB 잠금 아래 수행한다. 잘못된 보고서나 끊긴 참조를 제출하면 반영하지 않는다. 파일 기록 실패 시 기존 온톨로지와 계획을 유지한다. 파일 교체 후 디렉터리 동기화에 실패하면 기존 스토리지 규칙에 따라 DB를 닫는다.
- 변경된 근거를 사용한 계획과 그 실행 결과를 제거한다. 이전 이름으로 실행하면 거절된다. `resolve_request`로 다시 해석한 뒤 목적이 정해지면 `prepare_request`로 같은 이름을 등록할 수 있다. 무관한 계획은 컴파일된 객체와 결과를 유지한다.
- 명시적으로 보관된 이전 답변 중 무효화된 항목은 재사용을 해제한다. 규칙을 되돌려도 그 답변이 자동으로 살아나지 않는다. 나머지 답변은 변경된 전제에 연결되지 않았음을 확인한 후 새 버전에 이어 쓴다. 아직 제출되지 않은 답변은 요청, 선택지, 관련 근거와 해당 근거의 변경 버전에 묶인다.
- 파일에는 온톨로지, 맥락 버전, 변경된 근거의 버전, 저장된 질의와 답변의 유효 상태를 보존한다. 다시 열면 보고서와 이력의 그래프를 재구성한다. 실행 계획, 쿼리 캐시, 마지막 변경 통계는 세션 단위다. 직접 온톨로지 파일을 바꿔 로드하는 경우에는 이전 전제를 확인할 변경 내역이 없어 전체 정의 버전 확인을 유지한다.

## 비교 결과

각 변경을 동일한 초기 상태에서 독립적으로 적용했다. [이전 비교](results/context.json)의 한국어 요청 48개, 의도별 75건을 사용했다. 매번 자동으로 확정된 59건을 계획으로 설치했고, 기존에 질문이 필요했던 16건은 사용자가 아직 답하지 않은 상태로 두었다. 기존 질문 16건은 두 방식에서 각 변경마다 다시 제시했다.

| 독립적인 변경 | 재검증 대상 계획 | 추가 질문 | 전체 검증 시간 | 선택적 검증 시간 |
|---|---:|---:|---:|---:|
| 배송 담당자를 상품 기획으로 이동 | 59 → 6 | 8 → 2 | 3,111.5 ms | 371.9 ms |
| 분석 역할의 재고 기본값 변경 | 59 → 4 | 5 → 0 | 2,984.4 ms | 122.5 ms |
| 재무팀 매출 정책 수정 | 59 → 4 | 6 → 0 | 3,130.0 ms | 204.6 ms |
| 분석팀 매출 정책 추가 | 59 → 9 | 6 → 1 | 3,240.9 ms | 432.8 ms |
| 보고서의 주문일 기준을 배송일로 변경 | 59 → 1 | 6 → 0 | 2,882.4 ms | 113.7 ms |
| **합계** | **295 → 24** | **31 → 3** | **15,237.9 ms** | **1,200.5 ms** |

- 변경으로 생긴 질문은 90.3% 감소했다. 원래 필요했던 80건까지 포함한 전체 질문은 111건에서 83건으로 25.2% 줄었다. 남은 새 질문은 역할 이동으로 주문 건수 기준을 잃은 두 요청과 새 정책의 영향을 받은 배송 매출 한 요청이었다.
- 다시 검증한 보고서가 30건에서 1건으로 줄었다. 재검증 구간의 Z3 `Solver.check` 호출은 3,616회에서 300회로 91.7% 줄었다. 최적화기 `Optimize.check`는 이 횟수에 포함하지 않는다.
- 각 변경마다 동일한 초기 온톨로지와 쿼리 분석 캐시를 사용했다. 전체 모드는 모든 업무 맥락 의존 계획과 이전 승인을 무효화하고 모든 보고서를 재검증하는 대조군이다. 과거에는 실행 중 맥락 변경 API가 없었으므로 이번에 비교용으로 구현했다.
- 변경 반영부터 필요한 요청 재해석, 자동 처리 계획 재등록, 질문 생성까지의 시간을 측정했다. 데이터 적재, 디스크 기록, 대기 시간, 모의 답변 이후 처리, 실제 조회 시간은 제외했다. 측정 중에는 업무 행에 접근할 수 없게 했다. 세 번 반복해 실행 순서를 번갈아 바꿨다. 각 행은 그 변경의 중앙값이고 합계는 회차별 합의 중앙값이다. 측정은 공유 개발 환경에서 회귀 테스트와 병행했다.
- 정답은 변경 시나리오에 맞게 별도로 지정했다. 모의 사용자가 올바른 답을 선택한다고 가정했다. 이전과 같은 목적을 고르는 것이 잘못인 사례도 포함했다. 두 방식의 최종 목적 일치와 별도로 예제 주문 16건에서 모든 실행 결과를 Python으로 계산해 대조했다. 이 수치를 일반 사용자의 오선택률로 해석할 수는 없다.

### 적용 범위

현재 선택적 변경은 맥락 네 영역에 한정된다. 기본 업무 지표, 스키마, 언어 규칙 및 트랜잭션 계약은 고정한다. 호스트가 사용자와 신뢰할 기준일을 전달해야 하며, 새 날짜나 다른 업무로 넘어가면 새 요청을 해석해야 한다. 이미 설치한 계획을 실행할 때 시스템 시계로 만료 여부를 자동 추론하지 않는다.

검증기 호출은 선택적으로 줄였지만 갱신 준비 과정에서 맥락 정의 전체를 검사하고 그래프의 복사본을 만든다. 보존할 이력의 버전도 갱신한다. 파일 DB에서는 기존 방식대로 스냅샷을 기록한다. 따라서 전체 저장 및 갱신 비용이 오직 변경된 노드 수에만 비례하지는 않는다.

## 재현

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m examples.context_graph
.venv/bin/python -m unittest discover -s tests -p test_context_graph.py
.venv/bin/python bench_context_graph.py --check
.venv/bin/python bench_context_graph.py --repeats 3
.venv/bin/python report_context_graph.py
```

`--check`는 한 번 다시 실행해 시간 외의 무효화 목록, 질문, 판정 호출 수, 목적 선택이 저장된 결과와 같은지 확인한다. `--repeats 3`은 로컬에서 시간을 다시 측정해 JSON을 갱신한다. 보고서 생성기는 원래 59개 계획을 다시 구성하고 변경 미리보기와 실제 측정 당시의 무효화 목록이 같은지 검사한다.
