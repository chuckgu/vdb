# 업무 맥락으로 조회 목적 좁히기

[75건 비교 보고서](results/context.html) · [측정 자료](results/context.json) · [전체 온톨로지](examples/context_ontology.json) · [실행 예제](examples/context.py) · [맥락 검증기](vdb/context.py) · [모호성 검증기](vdb/ambiguity.py) · [비교 실험](bench_context.py) · [테스트](tests/test_context.py)

**‘이번 달 고객별 매출’이라는 요청에 네 가지 해석이 가능할 때, 현재 업무에 유효한 해석이 한 가지라면 질문을 생략한다.** 기존 [모호성 검증](AMBIGUITY.md)은 후보 쿼리들의 결과가 항상 같은지 검사했다. 이번 단계에서는 먼저 사용자의 업무 맥락을 적용하고 남은 해석들에 같은 검사를 수행한다.

## 하나의 요청을 네 가지 업무에서 실행하기

```python
from examples.context import actor, model, seed
from vdb import Database

with Database(ontology=model) as db:
    text = "이번 달 고객별 매출"
    contexts = {
        "dispatch": actor("sora"),
        "finance": actor("min"),
        "cohort": actor("kim", report="orderCohort"),
        "cash": actor("jun"),
    }
    for plan, ctx in contexts.items():
        decision = db.prepare_request(plan, text, month=[10,20], context=ctx)
        assert decision["reason"] == "context"
        assert decision["context"] == db.explain(plan)["business"]["context"]

    pending = db.resolve_request(text, month=[10,20], context=actor("yeon"))
    assert pending["status"] == "clarify" and len(pending["choices"]) == 4
    seed(db)
    assert [sum(row["value"] for row in db.run(plan)["rows"]) for plan in contexts] == [
        870, 1300, 780, 1670
    ]
```

| 업무 맥락 | 적용 근거 | 선택된 기준 | 예제의 고객별 금액 합계 |
|---|---|---|---:|
| 배송팀 | 역할의 기본 지표 | 배송일 기준 배송 완료액 | 870원 |
| 재무팀 | 역할로 총액·순액을 남기고 조직 정책 적용 | 결제일 기준 순결제액 | 1,300원 |
| 주문일 보고서 작성 | 기존 쿼리의 지표, 기간, 고객별 그룹 검증 | 주문일 기준 배송 완료액 | 780원 |
| 결제 담당 | 역할의 기본 지표 | 결제일 기준 총결제액 | 1,670원 |
| 추가 근거가 없는 분석 담당 | 서로 다른 결과 네 가지 | 사용자에게 질문 | 답변 대기 |

날짜는 실험용 논리 일자다. 조회 구간 `month=[10,20]`은 10일 이상 20일 미만이다. `context.day`는 규칙이 적용되는 기준일이며 예제에서는 40일이다. 금액은 예제 주문 16건을 나중에 적재해 확인한 값이다.

## 어떤 근거를 신뢰하는가

온톨로지의 `workflow.context`에는 다음 다섯 항목이 있다.

| 항목 | 검증과 사용 방식 |
|---|---|
| `users` | 사용자의 조직과 역할 목록을 지정한다. 다른 조직 역할과의 연결을 거절한다. |
| `roles` | 업무 주제별로 기본 목적 집합을 선언한다. 역할 이름에서 관행을 추측하지 않는다. |
| `policies` | 조직, 선택적 역할 목록, 주제, 허용 목적, 유효 기간, 필수 여부를 지정한다. 역할 목록을 생략하거나 비우면 그 조직 전체에 적용한다. |
| `reports` | 기존 집계 쿼리와 선언된 목적을 같이 저장한다. 온톨로지를 읽을 때 기존 의도 검증기로 쿼리의 동등성을 검사한다. 요청에 보고서가 지정되면 주제, 조회 기간, 대상, 그룹 키까지 일치해야 한다. |
| `history` | 사용자, 업무, 보고서, 요청, 정형 목적, 승인 당시 정의 버전, 재사용 동의와 만료일을 저장한다. |

신뢰하는 호스트가 `context={"user":"min","task":"analysis","day":40}`처럼 지정한다. 보고서가 열려 있다면 `report`도 넣는다. 사용자가 자연어로 역할을 지정하거나 요청 객체에 역할을 직접 넣을 수 없다. 맥락을 선언한 온톨로지에서는 두 요청 API 모두 이 값이 필요하다. 이전 온톨로지와 기존 직접 쿼리 API의 동작은 유지했다.

### 결정 절차

1. 한국어 요청과 명시된 조건을 해석해 유한한 목적 집합을 얻는다. ‘매출’과 ‘매출액’처럼 같은 주제의 표현은 하나로 정규화한다.
2. 해당 조직과 역할에서 유효한 필수 정책과 지정된 보고서의 목적 집합을 차례로 교차한다. 공통 목적이 없으면 `blocked`다. 만료되거나 범위가 맞지 않는 지정 보고서도 실행을 차단한다. 모르는 사용자나 허용되지 않은 보고서는 오류로 처리한다.
3. 역할의 기본값, 기본 정책, 동의한 이전 답변을 함께 적용한다. 교집합이 비면 기본값 전체를 버리고 필수 조건과 사용자의 명시적 기준을 유지한다. 예를 들어 재무팀이 ‘주문일 기준 매출’을 명시하면 순결제액 기본값을 적용하지 않는다.
4. 남은 목적별로 쿼리를 검증한다. 결과가 항상 같은 후보끼리 묶고 하나만 남으면 `resolved`다. 허용되는 거래에서 결과 차이를 증명하면 `clarify`와 선택지를 반환한다. 판단이 끝나지 않으면 `unproved`로 보류한다. 사용자 답변 없이 미결 계획을 설치할 수 없다.
5. `context.evidence`에서 적용하거나 배제한 규칙과 이유를 확인할 수 있다. `original`, `required`, `remaining`은 각각 최초 후보, 필수 조건 적용 후 후보, 최종 후보 목록이다. `classes`는 이전 단계의 결과 동등성 검사까지 거친 묶음이다. 질문에 대한 답변은 사용자, 업무, 날짜, 보고서, 요청 내용과 관련 근거에 묶인다.

목적 후보를 좁히는 검증은 유한 집합의 교집합으로 계산한다. 기존 보고서와 목적의 동등성 검증, 쿼리 결과 동등성 및 거래 반례 탐색에는 Z3를 사용한다. 사용자나 역할의 실제 심리적 의도를 수학적으로 증명하는 기능은 없다. 예를 들어 배송 담당자가 이번에만 순결제액을 원한다면 이를 요청에 명시하거나 업무 맥락을 바꿔야 한다.

## 이전 답변 기록과 철회

```python
from examples.context import actor, model
from vdb import Database

with Database(ontology=model) as db:
    ctx = actor("yeon", "closing", day=40)
    text = "결제액"
    question = db.resolve_request(text, context=ctx)
    answer = next(c["answer"] for c in question["choices"]
                  if c["answer"]["goal"] == "paymentNet")
    # 사용자가 순결제액을 선택하고 같은 업무에서 재사용하는 데 동의한 경우
    db.record_request("closingNet", text, ctx, expires=50, answer=answer, reuse=True)
    same = db.resolve_request("결제 금액", context=dict(ctx, day=41))
    assert same["intent"]["goal"] == "paymentNet"
    assert db.resolve_request(text, context=dict(ctx, day=50))["status"] == "clarify"
    assert db.resolve_request(text, context=dict(ctx, task="other"))["status"] == "clarify"
    db.forget_request("closingNet", "yeon")
    assert db.resolve_request(text, context=ctx)["status"] == "clarify"
```

- 미리보기와 실행만으로는 이력이 쌓이지 않는다. `record_request`는 요청과 답변을 다시 검증한다. 기본값 `reuse=False`로 기록한 관찰이나 자동 결정은 후속 추론의 동의 근거가 될 수 없다. 재사용에는 명시적인 답변과 `reuse=True`가 모두 필요하다.
- 같은 사용자·업무·보고서이고 최초 후보 목록, 주제, 기간, 대상, 그룹이 일치해야 한다. 승인일은 포함하고 만료일은 제외한다. 다른 사용자와 다른 업무의 이력은 요청의 근거 목록에 넣지 않는다. 온톨로지 정의가 달라지거나 관련 정책의 적용 상태가 바뀌면 재사용하지 않는다.
- `record_request`와 `forget_request`는 DB 잠금 안에서 온톨로지 이력을 변경한다. 파일 DB에서는 기존 원자적 저장 방식을 사용하고 오류 시 메모리 변경도 되돌린다. `db.ontology_plan()["source"]["workflow"]["context"]["history"]`로 확인한다. 저장 후에는 변경된 온톨로지가 파일에 있으므로 `Database(path=...)`로 다시 연다.
- 만료와 철회는 후속 목적 선택에 적용된다. 이미 설치한 계획은 컴파일 당시의 의미를 유지한다. 새 요청과 업무 변경 시에는 다시 해석해야 한다. 만료된 이력은 자동 삭제되지 않는다.
- 이 실험은 신뢰하는 호출자와 온톨로지를 전제로 한다. 인증, DB 접근권한, 파일 무결성, 사용자별 저장 격리는 호스트가 담당해야 한다. `ontology_plan`과 직접 쿼리 API를 포함한 관리 인터페이스는 신뢰하는 코드에서만 사용한다. 맥락 규칙은 해당 주제의 요청 해석에 적용된다.

## 이전 방식과의 비교

이전 실험의 한국어 문장 48개와 정답 묶음 75건을 유지했다. 역할, 조직, 보고서, 이전 질의는 합성 업무 시나리오에 맞춰 수작업으로 배정했다. 컴파일러는 자동 선택 때 정답을 보지 않는다. 질문이 발생하면 모의 사용자가 정답에 해당하는 선택지를 고른다. 동등성이 입증된 같은 묶음 안에서는 어느 목적을 골라도 맞는 것으로 센다.

| 누적 적용한 근거 | 질문 | 직전 단계 대비 감소 | 자동 처리 | 오선택 |
|---|---:|---:|---:|---:|
| 기존 결과 동등성 검증 | 48 | — | 27 | 0 |
| 역할 추가 | 36 | 12 | 39 | 0 |
| 조직 정책 추가 | 28 | 8 | 47 | 0 |
| 지정 보고서 추가 | 22 | 6 | 53 | 0 |
| **승인된 이전 질의 추가** | **16** | **6** | **59** | **0** |

질문이 **32건 감소해 66.7% 줄었다.** 자동 처리율은 36.0%에서 78.7%가 됐다. 사용자가 답하지 않으면 나머지 16건은 완료되지 않는다. 각 근거가 줄인 질문 수는 적용 순서에 따라 달라질 수 있다.

- 같은 사용자와 주제에서 현재 선택지에 해당하는 가장 최근 등록 목적을 조건 없이 쓰는 별도 비교도 했다. 보고서 단계에서 질문이 남은 경우에만 이 방법을 적용했다. 질문은 10건, 잘못된 자동 선택은 5건이었다.
- 기존 이력 8건을 공개 API로 다시 만들었다. 7건은 재사용에 동의했고 1건은 관찰만 기록했다. 이 8건도 두 방식에서 모두 질문이 필요했다. 과거 질문까지 포함하면 기존 56건, 답변과 함께 동의를 받으면 24건이다. 매회 동의를 따로 물었다고 가정하면 32건이다. 이 마지막 조건에서는 **이력만 추가해 아낀 질문 6건보다 동의 질문 8건이 더 많다.** 이번 실험 구간에서 이력의 단독 효과를 볼 때는 동의 비용을 고려해야 한다.
- 남은 질문 16건 중 14건은 관찰 입력이 같고 정답은 다른 6개 묶음에 속한다. 각 묶음에서 가장 많은 정답을 맞히는 고정 선택을 해도 오선택은 합계 8건 이상이다. 같은 입력에 같은 결정을 내리는 방식에 대한 이 표본의 하한이다. 나머지 2건은 기본값 충돌 또는 정보 부족으로 질문을 유지했다.
- 다섯 단계의 계획 375개를 실제 데이터에 접근할 수 없는 상태에서 등록한 뒤 16개 예제 주문을 적재하고 실행했다. 모든 결과가 독립적인 Python 계산과 일치했다. 별도 경계 사례 13건은 질문 8건, 요청 차단·거절 5건이었다. 이 13건은 비교 분모에 넣지 않았다.
- 실제 사용자 로그나 무작위 대조 연구가 아니다. 합의된 기본값이 실제 업무와 어긋나거나 사용자가 의도를 바꾼 사실이 기록되지 않았다면 오선택이 생길 수 있다. 표본에서 0건이었다는 수치는 일반적인 무오류 보장이 아니다.

## 재현

Python 3.12와 저장소에 고정된 Z3 버전으로 검사했다. 저장소 루트에서 실행한다.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m examples.context
.venv/bin/python -m unittest discover -s tests -p test_context.py
.venv/bin/python bench_context.py --check
.venv/bin/python report_context.py
```

`--check`를 빼면 측정 자료를 갱신한다. 보고서는 네트워크 연결 없이 브라우저에서 열 수 있다. JSONL을 쓰려면 `.venv/bin/python -m vdb --ontology examples/context_ontology.json`으로 실행한 후 한 줄에 요청 한 개를 보낸다.

```json
{"op":"resolve_request","text":"이번 달 고객별 매출","month":[10,20],"context":{"user":"min","task":"analysis","day":40}}
```
