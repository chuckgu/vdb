# VDB · 조회 결과의 조건을 다음 연산에 넘기는 데이터베이스

VDB는 정제 타입과 쿼리 간 데이터 흐름을 실험하는 독립형 임베디드 DB다. Rust와 redb로 만든 저장 코어가 VDL 선언을 직접 컴파일하고 실행한다. Python 구현은 판정을 대조하는 참조용으로 유지한다. SQLite는 조인 실험에서 결과를 대조하는 데만 쓴다.

**Rust 증명 저장 자동 선택 · [사용법과 비용 모델](RUST_RETENTION.md) · [세 방식 비교와 규칙별 결정](results/rust_retention.html) · [구현](crates/vdb-core/src/vdl/retention.rs) · [측정 자료](results/rust_retention.json)**

새 VDL 파일은 기본적으로 규칙별 검사 비용과 변경 빈도, 증명 갱신 비용을 분석해 저장 대상을 선택한다. 이전 전체 저장 방식은 `vdl-init` 끝에 `--all-proofs`를 붙여 선택한다. 에이전트 4개와 5개 도메인에서 세 방식으로 138,240건을 커밋하고 270회 재개방했다. 8행의 미저장 대비 처리량 하락폭은 17.9%에서 4.6%로 줄었다. 3,072행에서는 전체 저장보다 7.4%, 미저장보다 61.0% 빨랐다. 768행 물류는 여전히 미저장보다 13.9% 느렸다.

**Rust 증명 저장과 의존성 그래프 · [사용법과 설계](RUST_PROOFS.md) · [규모별 비교](results/rust_proofs.html) · [구현](crates/vdb-core/src/vdl/graph.rs) · [측정 자료](results/rust_proofs.json)**

저장된 모델 판정과 행·그룹 증명을 재사용한다. 에이전트 4개로 5개 도메인에서 92,160건을 커밋하고 새 프로세스에서 180회 재개방했다. 커밋 전후 강제 종료 10회 모두 예상 상태로 복구됐다. 도메인당 초기 업무 행 3,072개에서 재검증 시간은 89.2%, DB 열기 시간은 97.6% 줄고 처리량은 48.2% 늘었다. 8행과 768행에서는 전체 처리량이 낮아졌다.

**Rust 코어의 VDL 1 검증 · [실행과 설계](RUST_VDL.md) · [조건별 증명과 처리량](results/rust_vdl.html) · [Rust 컴파일러](crates/vdb-core/src/vdl/compiler.rs) · [측정 자료](results/rust_vdl.json)**

기존 5개 도메인 선언을 그대로 사용했다. Python과 조건 판정 161건, 거래 결과 72건, 잘못된 선언 거절 10건이 일치했다. 업무 조건 113건 중 69건을 모델 컴파일 단계에서 증명했다. 같은 redb 저장 경로에서 검증을 활성화하면 처리량 중앙값은 초당 2,668건에서 2,484건으로 6.9% 감소했다. 최초 컴파일과 모델 증명의 재생성에는 Z3 실행 파일이 필요하다.

**Rust 독립 실행형 DB 코어 · [설치와 명령](CORE.md) · [복구·처리량 비교](results/core.html) · [Rust 라이브러리](crates/vdb-core/src/lib.rs) · [물류 예제](examples/core/inventory.jsonl)**

저장된 스키마와 데이터, 참조, 그룹별 합계와 버전을 다시 열 때 검사한다. 20회 프로세스 강제 종료 실험에서 부분 커밋은 없었다. 100행씩 묶어 저장할 때 초당 처리량은 기존 Python 파일 모드의 24.39배였다. 작업별로 저장 구조와 접근 경로의 영향이 다르다.

```bash
cargo build --release --locked
target/release/vdb init demo.redb examples/core/inventory.json
target/release/vdb open demo.redb < examples/core/inventory.jsonl
target/release/vdb audit demo.redb
```

**범용 온톨로지와 제약조건 언어 VDL 1 · [다섯 도메인 판정 보기](results/domains.html) · [문법과 재현](DOMAINS.md) · [예제](examples/domains.py) · [측정 자료](results/domains.json)**

같은 컴파일러에 예약·인사·의료·물류·멀티테넌트 SaaS의 JSON 모델을 적용했다. 검토한 30개 요구 가운데 25개를 선언으로 표현했다. 26개 연산에 적용되는 업무 검증 113건 중 59건은 타입과 불변조건으로, 10건은 실행 조건을 전제로 증명했다. 44건은 실제 입력과 저장된 행을 확인한다. 기존 엔진을 수정하지 않고 별도 패키지로 추가했다. 설치 후 `.venv/bin/python -m vdl examples/domains/reservation.json`으로 첫 모델을 검사할 수 있다.

**정책 변경과 증명 복구 · [계획별 근거와 비교 결과](results/repair.html) · [설계와 재현](REPAIR.md) · [예제](examples/repair.py) · [측정 자료](results/repair.json)**

`update_context(..., mode="repair")`가 정책 변경 전후의 논리적 함의를 검사한다. 기존 선택적 무효화로 제거하던 계획 24건 중 15건을 복구했다. 합성 요청 375건에서 오선택은 두 방식 모두 0건이었고 변경으로 생긴 질문은 3건에서 2건으로 줄었다. 전체 재검증 시간은 36.5% 줄었으며 잠금 안에서 변경을 반영하는 시간은 늘었다. 설치 후 `.venv/bin/python -m examples.repair`로 시작한다.

**업무 맥락 변경과 선택적 재검증 · [변경 전파 경로와 비교 결과](results/context_graph.html) · [설계와 재현](CONTEXT_GRAPH.md) · [예제](examples/context_graph.py) · [측정 자료](results/context_graph.json)**

`update_context`가 역할, 정책, 보고서 변경의 영향을 증명 그래프로 추적한다. 다섯 가지 변경을 각각 적용한 실험에서 기존 계획 295건 중 271건을 재사용했다. 전체 재검증과 비교해 변경 때문에 생긴 질문은 31건에서 3건으로 줄었다. 합성 사례 375건에서 질문에 정확히 답한다고 가정했을 때 두 방식 모두 오선택은 0건이었다. 설치 후 `.venv/bin/python -m examples.context_graph`로 시작한다.

**업무 맥락 검증 · [75건의 결정과 근거](results/context.html) · [설계와 재현](CONTEXT.md) · [온톨로지](examples/context_ontology.json) · [예제](examples/context.py) · [측정 자료](results/context.json)**

`resolve_request`가 역할, 조직 정책, 검증된 보고서 정의, 사용자가 재사용에 동의한 이전 답변으로 업무 목적을 좁힌다. 이전과 동일한 합성 사례 75건에서 질문은 48건에서 16건으로 66.7% 줄었고 오선택은 두 방식 모두 0건이었다. 맥락은 수작업으로 배정했고 질문에는 정확히 답한다고 가정했다. 설치 후 `.venv/bin/python -m examples.context`로 시작한다.

**업무 목적의 모호성 검증 · [48개 요청과 답변 비교](results/ambiguity.html) · [설계와 재현](AMBIGUITY.md) · [온톨로지](examples/ambiguity_ontology.json) · [예제](examples/ambiguity.py) · [측정 자료](results/ambiguity.json)**

`resolve_request`가 등록된 한국어 표현으로 업무 목적을 해석한다. 같은 결과가 증명된 해석은 합치고 결과가 달라지는 거래가 있으면 선택지를 제시한다. `prepare_request`는 확정된 목적만 등록한다. 합성 사례 75건에서 첫 후보 자동 선택의 오선택은 27건, 복수 후보마다 묻는 방식의 불필요한 질문은 14건이었다. 증명 방식은 27건을 자동 처리하고 48건에 질문했다. 사용자가 정확히 답하면 두 오류 모두 0건이었다. 설치 후 `.venv/bin/python -m examples.ambiguity`로 시작한다.

**의도 기반 집계 쿼리 검증 · [66개 쿼리 비교](results/intent.html) · [설계와 재현](INTENT.md) · [온톨로지](examples/intent_ontology.json) · [예제](examples/intent.py) · [측정 자료](results/intent.json)**

`plan_intent`가 업무 목적에 맞는 집계 쿼리를 생성하고 제출된 후보가 같은 결과를 보장하는지 검사한다. `prepare_intent`로 검증된 계획을 설치한다. 실행은 성공하지만 업무 결과가 틀린 42개 사례에서 기존 검증은 5개, 의도 검증은 41개를 거절했다. 증명 보류 1개는 탐지에서 제외했다. 정상 24개는 모두 승인했다. 설치 후 `.venv/bin/python -m examples.intent`로 시작한다.

**전자상거래 검증 컴파일러 · [67개 사례와 반례](results/commerce.html) · [설계와 재현](COMMERCE.md) · [온톨로지](examples/commerce_ontology.json) · [예제](examples/commerce.py) · [측정 자료](results/commerce.json)**

`workflow`에 업무 전제와 변경 결과, 키별 합계 규칙을 정의한다. `prepare_action`이 에이전트가 제출한 변경식을 검증하고 `run_action`이 여러 테이블을 한 번에 갱신한다. 진단용 오류 44건 중 31건은 실행 전, 12건은 실행 중 차단했다. 에이전트 8개가 주문 4만 건을 처리했고 최종 120,005개 행이 독립 계산과 일치했다. 설치 후 `.venv/bin/python -m examples.commerce`로 실행한다.

**변동 급여와 입금 지연·취소 검증 · [결과와 송금 한도 시뮬레이션](results/robust.html) · [설계와 사용법](ROBUST.md) · [예제](examples/robust.py) · [측정 자료](results/robust.json)**

`plan_schedule(..., mode="robust")`가 가능한 급여액과 입금 시점을 모두 고려해 계좌별 최소 가용액을 계산한다. `add_obligations`로 새 의무를 등록하고 `observe_schedule`로 확정된 정보를 반영한다. 100만 계좌 실험에서 필수 업무 실패는 예상값 기준 1,018건에서 0건으로 줄었다. 정상 송금 거절률은 예상값 기준 9.81%, 전액 보호 18.11%, 새 방식 13.25%였다. 설치 후 `.venv/bin/python -m examples.robust`로 실행한다.

**급여와 준비금 일정 검증 · [만기별 결과와 송금 시뮬레이션](results/schedule.html) · [설계와 사용법](SCHEDULE.md) · [예제](examples/schedule.py) · [측정 자료](results/schedule.json)**

`plan_schedule`은 예정 거래를 역순으로 분석해 계좌별 최소 가용액과 합계 조건을 도출한다. `install_schedule`로 이 조건을 활성화한 뒤 각 만기에 `settle_schedule`로 지급한다. 100만 계좌 실험에서 필수 업무 실패는 3,076건 중 1,097건에서 0건으로 줄었다. 정상 송금 거절률은 기존 방식 0%, 전액 보호 2.52%, 확정 입금 반영 1.98%였다. 설치 후 `.venv/bin/python -m examples.schedule`로 실행한다.

**송금과 준비금 변경 가능성 보존 · [금액별 승인 범위](results/freedom.html) · [설계와 사용법](FREEDOM.md) · [실행 예제](examples/freedom.py) · [측정 자료](results/freedom.json)**

`resolve_ontology(..., preserve=["pay", "edit_Reserve_amount"])`가 같은 제안 집합과 필수 조건을 유지하면서 향후 거래가 가능한 범위를 넓힌다. 100만 계좌 실험에서 두 방식 모두 23건 중 21건을 반영했다. 기존 불변조건과 새 필수 목적을 충족한 평가 요청 중 거절은 8,260건에서 0건으로 줄었고 규칙 변경 시간은 21.29% 증가했다. 설치 후 `.venv/bin/python -m examples.freedom`으로 실행한다.

**업무 규칙 충돌 해결 · [회차별 조정 근거와 비용](results/resolution.html) · [설계와 사용법](RESOLUTION.md) · [실행 예제](examples/resolution.py) · [측정 자료](results/resolution.json)**

`plan_resolution`과 `resolve_ontology`는 에이전트가 명시한 범위에서 공통 기준을 도출하고 기존 불변조건과 필수 목적을 증명한다. 100만 계좌 실험에서 제안 21건 중 원안 9건과 조정안 10건을 반영했다. 기존 병합기 대비 자동 병합률이 42.86%에서 90.48%로 올랐고 3번 측정한 재검증 시간 절감률의 중앙값은 48.95%였다. 대규모 중복 검사를 피한 두 회차에서 절감이 집중됐다. 설치 후 `.venv/bin/python -m examples.resolution`으로 실행한다.

**여러 에이전트의 온톨로지 병합 · [회차별 판정과 비용](results/merge.html) · [설계와 사용법](MERGE.md) · [실행 예제](examples/merge.py) · [측정 자료](results/merge.json)**

`plan_merge`와 `merge_ontology`가 공통 버전에서 작성한 제안들을 비교한다. 동치 변경은 합치고, 함께 적용하면 모순이 되거나 기존 보장이 사라지는 제안은 보류한다. 100만 계좌 실험에서 제안 31건 중 21건을 반영했다. 같은 변경을 기존 방식으로 순차 적용할 때보다 기존 행 검사 수가 66.59%, 정책 변경 시간이 48.12% 줄었다. 설치 후 `.venv/bin/python -m examples.merge`로 실행한다.

**온톨로지 변경 검증 · [정책 전환 10건 비교](results/evolution.html) · [설계와 사용법](EVOLUTION.md) · [에이전트 예제](examples/evolution.py) · [측정 자료](results/evolution.json)**

`plan_ontology`가 기존 규칙과 새 규칙의 논리적 관계를 판정한다. `evolve`는 기존 데이터와 증명 중 필요한 부분만 검사하고 정책을 원자적으로 바꾼다. 100만 계좌에서 변경 후보 10건 중 7건을 적용하고 3건을 거절했다. 전체 재검증과 판정이 모두 일치했으며 컴파일을 포함한 사전 검사 시간 합계는 24.60초에서 4.58초로 줄었다. 설치 후 `.venv/bin/python -m examples.evolution`으로 실행한다.

**온톨로지 컴파일러 · [설계와 사용법](ONTOLOGY.md) · [업무 정의](examples/ontology.json) · [생성 결과](results/ontology-plan.json) · [100만 계좌 실험](results/ontology.html) · [실측 자료](results/ontology.json)**

`Database(ontology=model)`에 업무 개념, 관계, 불변조건을 전달하면 테이블, 참조 검사, 송금과 수정 계획, 증명 그래프와 변경 전파 규칙을 생성한다. 8개 에이전트의 송금 194,870건을 커밋하고 10억 원을 보존했다. 준비금 변경 요청 24건 중 부족을 일으킨 6건은 반영 전에 거절했다. 설치 후 `.venv/bin/python -m vdb --ontology examples/ontology.json < examples/ontology.jsonl`로 실행한다.

**증명 의존성 그래프 · [회차별 증명 탐색](results/proofs.html) · [설계와 재현](PROOFS.md) · [에이전트 예제](examples/proofs.jsonl) · [JSON-LD](results/proofs.jsonld) · [실측 자료](results/proofs.json)**

여러 에이전트가 이름이 붙은 합계 조건을 공유하고 `derive`로 새 결론을 등록한다. 컴파일러가 논리적 함의와 반증 경로를 확인한다. 100만 계좌에서 8개 에이전트가 송금하는 동안 준비금을 24회 변경했다. 기존 독립 합계 캐시와 비교해 파생 조건 직접 계산은 144회에서 6회로, 같은 기록을 재생한 증명 유지 시간은 34.6% 줄었다.

**여러 테이블의 합계 증명과 재사용 · [100만 계좌 보고서](results/totals.html) · [설계와 재현](TOTALS.md) · [실행 예제](examples/totals.jsonl) · [원자료](results/totals.json)**

`certify_total`로 계좌 잔액 합계와 준비금 합계의 관계를 저장한다. 송금이 각 합계를 보존한다는 사실을 컴파일 시점에 증명하고, 조회와 후속 송금에서 재사용한다. 에이전트 8개가 100만 계좌에서 송금 259,784건을 커밋하는 동안 총액 10억 원을 유지했다. 같은 스냅샷 16개를 비교했을 때 전체 재합산 대비 증명 갱신·확인 시간은 99.89%, 변경 계좌 동기화까지 포함한 시간은 66.71% 줄었다.

**행별 증명 저장과 재사용 · [실험 보고서](results/facts.html) · [설계와 재현](FACTS.md) · [실행 예제](examples/facts.jsonl) · [원자료](results/facts.json)**

`certify`로 등록한 조건의 참·거짓을 데이터와 함께 저장한다. 에이전트는 `where_facts`로 해당 행을 고르거나 `using_facts`로 조회·송금 검사를 줄일 수 있다. 가용액이 100원 부근인 계좌의 혼합 실험에서 대상 조건 평가가 69,632회에서 6,710회로 줄었다. 변경된 두 계좌만 재검사하는 기준에서도 40.7%를 더 생략했다. 단순 정수 조건에서는 인덱스 관리 비용으로 실행 시간이 늘었다.

**재배치 판단의 신뢰도와 자동 복귀 · [실험 보고서](results/confidence.html) · [설계와 재현](CONFIDENCE.md) · [실행 예제](examples/confidence.py) · [원자료](results/confidence.json)**

`enable_commits("pay", adaptive=True, migration="auto", calibrate=True, timing="confidence")`로 후속 송금 경로에서 판단 신뢰도를 학습한다. 예측 근거가 약하면 기존 자동 선택을 적용한다. 기존 자동 선택 대비 처리량 중앙값은 짧은 변화에서 4.29%, 장기 패턴에서 2.21% 높았다. 두 조건 모두 95% 구간이 0을 포함했다. 학습 이력을 유지한 채 짧은 변화에서 장기 패턴으로 넘어간 구간에서는 처리량이 6.81% 낮았다.

**재배치 여부와 시점 자동 결정 · [실험 보고서](results/payback.html) · [설계와 재현](PAYBACK.md) · [실행 예제](examples/payback.py) · [원자료](results/payback.json)**

`enable_commits("pay", adaptive=True, migration="auto", calibrate=True, timing="payback")`로 예상 절감 시간과 계획·이동 비용을 비교한다. 짧고 긴 변화가 섞인 실험에서 기존 자동 선택 대비 불필요한 전환이 24회에서 8회로 줄고, 누적 재배치 시간은 41.1% 감소했으며 처리량은 6.8% 늘었다. 긴 변화만 반복할 때는 처리량이 9.0% 낮아졌다.

**비용 모델 자동 보정 · [전환별 예측과 실측](results/calibration.html) · [설계와 재현 방법](CALIBRATION.md) · [실행 예제](examples/calibration.jsonl) · [원자료](results/calibration.json)**

`enable_commits("pay", adaptive=True, migration="auto", calibrate=True)`로 실행 결과를 다음 전환의 비용 예측에 반영한다. 8개 에이전트의 접근 그룹을 계속 바꾼 실험에서 동일 전환의 예측 오차는 5.1%, 누적 재배치 시간은 7.8% 줄었다. 건당 커밋 대기는 3.1% 늘었고 처리량은 거의 같았다. 세 가지 조건에서 송금 12,845,056건과 전환 790회의 총액 보존을 확인했다.

**병렬 재배치와 비용 기반 선택 · [성능과 선택 근거](results/migration.html) · [설계와 재현 방법](MIGRATION.md) · [실행 예제](examples/migration.jsonl) · [원자료](results/migration.json)**

`enable_commits("pay", partitions=8, adaptive=True, migration="auto", migration_workers=4)`를 사용하면 이동량과 잠금 경합을 고려해 전역·단계별·병렬 전환을 선택한다. 독립적인 네 쌍에서 32,768개 계좌를 옮기는 비교에서 단계별 대비 재배치 시간이 75.7% 줄고 커밋 처리량은 20.7% 늘었다. 건당 커밋 대기는 3.2% 늘었다. 작은 부하에서는 자동 선택의 추가 비용이 더 클 수 있다.

**파티션별 단계 전환 · [커밋 대기 비교](results/staged.html) · [독립성 증명과 사용법](STAGED.md) · [실행 예제](examples/staged.jsonl) · [자동 감지 원자료](results/staged.json)**

`enable_commits("pay", partitions=8, adaptive=True, migration="staged")`로 이동 단계마다 출발·도착 파티션만 잠근다. 262,144개 계좌 중 8,192개를 옮기는 동일 계획 비교에서 건당 대기가 49.4% 줄고 커밋 처리량이 47.1% 증가했다. 32,768개 계좌에서는 처리량이 6.2% 줄었다. 접근 패턴 감지부터 응답까지 포함한 128개 계좌 실험도 별도로 제공한다.

**실행 중 자동 재배치 · [회복 구간과 전환 비용](results/adaptive.html) · [설계와 재현 방법](ADAPTIVE.md) · [실행 예제](examples/adaptive.jsonl) · [실험 원자료](results/adaptive.json)**

인메모리 원장에서 `enable_commits("pay", partitions=8, adaptive=True)`로 켠다. 에이전트별 접근 기록과 잠금 경합을 관측하고 배치 변경이 유리하면 실행 중에 계좌를 옮긴다. 전환 때 계좌별 잔액과 보류액, 총액을 확인한다. 두 가지 패턴 변화 실험에서 감지 및 재배치 비용을 포함한 응답 처리량이 고정 배치 대비 10.9%, 12.0% 증가했다. `.venv/bin/python bench_adaptive.py`로 재현한다.

**물리적 배치 자동 선택 · [송금 경로와 잠금 경합 보고서](results/placement.html) · [컴파일 원리와 사용법](PLACEMENT.md) · [실행 예제](examples/placement.jsonl) · [실험 원자료](results/placement.json)**

커밋 엔진에 `enable_commits("pay", partitions=8, access=streams)`로 에이전트별 과거 접근 키를 전달한다. 컴파일러가 송금 관계와 독립적인 작업 사이의 잠금 경합을 분석해 계좌의 파티션과 메모리 순서를 정한다. `access`를 생략하면 기존 계좌 번호 배치를 사용한다. `.venv/bin/python bench_placement.py`로 재현한다.

**커밋 병렬화 · [처리량 보고서](results/commits.html) · [설계와 측정 방법](COMMITS.md) · [실행 예제](examples/commits.jsonl) · [실측 데이터](results/commits.json)**

인메모리 원장에서 `enable_commits`로 네이티브 커밋을 활성화할 수 있다. 독립적인 송금은 계좌 파티션별로 커밋하고, 한 제출 안에서 교환 가능한 연속 송금은 변화량을 병합한다. C++17 컴파일러가 있는 환경에서 `.venv/bin/python bench_commits.py`로 재현한다. 기존 API와 파일 DB는 기본 실행 방식을 유지한다.

**병렬 송금 실험 · [처리량과 충돌 비교](results/parallel.html) · [증명과 자동 선택 원리](PARALLEL.md) · [실행 예제](examples/parallel.jsonl) · [측정값](results/parallel.json)**

송금 두 건이 계좌를 공유하는 7가지 경우를 컴파일 시점에 검증한다. 기본값인 `strategy="auto"`는 실제 요청을 보고 독립 실행, 입금액 합산, 출금액 예약, 대기를 선택한다. `strategy="occ"`로 기존 방식을 실행할 수 있다. 설치 후 `.venv/bin/python bench_parallel.py --native-rounds 4000`으로 비교한다.

**동시 송금 실험 · [인터랙티브 보고서](results/transactions.html) · [트랜잭션 검증 원리](TRANSACTIONS.md) · [실행 예제](examples/transfers.jsonl) · [측정값](results/transactions.json)**

전용 원장에서 송금 전후 잔액과 총액 보존을 검증한다. 설치 후 `.venv/bin/python bench_transactions.py`를 실행하면 여러 클라이언트가 같은 상태를 읽고 경쟁하는 실험을 재현한다.

**조인 실험 · [조인·집계 보고서](results/groups.html) · [문법과 증명 원리](GROUPS.md) · [실행 예제](examples/commerce.jsonl) · [측정값](results/groups.json)**

여러 테이블과 이전 계획의 결과를 동등 조건으로 내부 조인하고, 여러 키로 묶어 합계와 행 수를 계산할 수 있다. 설치 후 `.venv/bin/python -m vdb --schema examples/commerce.json < examples/commerce.jsonl`로 시작한다. 아래 내용은 기존 단일 테이블 실험 기준이다.

**[측정 보고서 열기](results/report.html)** · [실험 원자료](results/metrics.json) · [정상 실행 예제](examples/session.jsonl) · [반례와 거절 예제](examples/counterexample.jsonl)

## 1. 가장 중요한 관찰

데이터가 한 행도 없는 상태에서 다음 세 계획을 컴파일할 수 있다.

| 계획 | 처리 내용 | 다음 단계에 남는 사실 |
|---|---|---|
| `eligible` | 잔액에서 보류액을 뺀 금액이 10,000원 이상인 행만 선택한다. 두 열을 각각 `gross`, `locked`로 바꾼다. | `gross - locked >= 10000` |
| `quote` | `@eligible`에서 1~5,000원인 수수료를 뺀다. | `5000 <= net <= 9223372036854775806` |
| `save` | `@quote`를 지급액 테이블에 넣는다. | 세 필드 모두 저장 타입을 만족한다. 새 키인지 확인해야 한다. |

두 열의 범위를 각각 계산하는 것만으로는 가용액의 하한을 알 수 없다. VDB는 필터 조건과 각 출력 열의 기호식을 함께 보존한다. 출력의 이름이 바뀌어도 두 열이 어떤 식으로 연결되는지 다음 컴파일러가 알 수 있다.

예를 들어 검증 적용 후 수수료 계산 코드에는 아래 세 줄만 남는다. 인수의 타입 검사는 행 반복문 밖에서 한 번 실행한다.

```python
def run(r, p, hit, fail):
    o = (r[0], ((r[1] - r[2]) - p[0]), p[0],)
    return o
```

### 4만 행 실험

고정한 합성 계좌 40,000건에서 20,000건을 선택했다. 매개변수로 실제 전달한 수수료는 3,000원이다. 컴파일러는 1~5,000원 범위 전체에 대해 증명한다. 두 모드의 중간 결과 전체와 최종 저장 데이터를 대조했다.

| 단계 | 모든 검사 실행 | 증명 적용 후 | 생략 |
|---|---:|---:|---:|
| 계좌 입력 | 200,000 | 200,000 | 0 |
| 계좌 조회 | 0 | 0 | 0 |
| 수수료 계산 | 40,001 | 1 | 40,000 |
| 지급액 저장 | 80,000 | 20,000 | 60,000 |
| **합계** | **320,001** | **220,001** | **100,000** |

- 계산의 사전조건과 결과 범위 두 항목, 저장할 세 필드의 타입까지 행별 검증 후보 5개를 모두 증명했다. 5개 중 3개는 이미 타입이 알려진 값을 대상 테이블로 옮기는 검사다.
- 입력 후에는 120,001회 중 100,000회(83.33%)를, 외부 입력까지 포함하면 320,001회 중 100,000회(31.25%)를 생략했다. 입력은 세 필드의 타입과 범위, 행 규칙 하나, 키 중복 하나를 확인한다. 출력 저장 시 키 중복 확인 20,000회와 수수료 인수 확인 1회가 남았다.
- 동일한 조회 결과를 JSON으로 내보낸 뒤 기본 타입과 `locked <= gross`만 선언한 새 테이블에 넣으면 총 340,001회를 실행한다. 재입력 검사가 100,000회, 잃어버린 가용액 조건 확인이 20,000회 추가된다. 외부에서 들어온 임의의 타입 주장을 신뢰하지 않는다.
- 입력한 모든 행을 일괄 환불할 때는 범위와 누계 한도 두 검사 모두 남았다. 한도가 충분한 행만 선택하면 두 검사 모두 제거할 수 있지만 필터에서 한도를 확인하고 부족한 행을 건너뛴다. 실패 시 의미가 달라지는 별개 연산이다.

### 속도 해석

제공된 측정에서 11쌍의 중앙값은 수수료 계산이 3.46 → 2.52 ms, 저장이 5.95 → 4.47 ms였다. 외부 입력을 포함한 전체 실행은 89.63 → 91.97 ms였다. 이번 실험은 전체 처리 속도 향상을 보여주지 못했다. 두 모드가 공유하는 입력 비용이 가장 크고 실행 시간 변동도 있다. 최초 준비에는 약 24 ms가 별도로 들었다.

전후 모드 모두 같은 컴파일러로 네 가지 코드(검사 유지·생략 각각에 계측 유무)를 한 번에 생성한다. 비교 대상은 같은 프로그램에서 실제 검사 분기를 유지하거나 제거한 효과다. 순수하게 증명기만 추가하는 비용이나 다른 DB와의 속도 차이는 여기서 측정하지 않았다.

## 2. 실행

Linux 또는 macOS, Python 3.10 이상을 사용한다. 다음 명령은 압축을 푼 프로젝트 디렉터리 기준이다.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m vdb --schema examples/schema.json < examples/session.jsonl
.venv/bin/python -m vdb --schema examples/schema.json < examples/counterexample.jsonl
.venv/bin/python -m unittest discover -s tests -v
```

첫 세션은 입력 전 세 계획을 준비하고, 생성 코드 두 버전을 출력하고, 2개 계좌 중 한 계좌의 순지급액 10,000원을 저장한다. 두 번째 세션에서는 일부러 조회 조건을 뺐다. 엄격 모드의 컴파일 거절과 일반 모드의 실행 시 거절을 볼 수 있다.

### 파일에 저장하고 다시 열기

```sh
.venv/bin/python -m vdb --schema examples/schema.json --file demo.vdb < examples/session.jsonl
echo '{"op":"records","table":"payouts"}' | .venv/bin/python -m vdb --file demo.vdb
```

이미 채워진 파일에 같은 입력을 다시 넣으면 키 중복으로 거절된다. 계획과 조회 결과는 세션에 속한다. 재시작하면 스키마와 저장된 행을 읽고 다시 검증한다.

### 벤치마크 재현

```sh
.venv/bin/python bench.py --rows 40000 --pairs 11
```

`results/metrics.json`과 `results/report.html`을 새 측정값으로 갱신한다. 이 문서의 수치는 배포한 최초 실험 기준이다. 기존 JSON으로 HTML만 다시 만들려면 `python3 report.py`를 실행한다. 보고서는 외부 네트워크 없이 브라우저에서 열린다.

## 3. 에이전트용 인터페이스

한 세션에서 JSON 객체 한 줄에 요청 하나를 보내고 한 줄에 응답 하나를 받는다. `ok`가 거짓이면 `error.code`와 함께 제약식, 필드, 반례 또는 행 위치가 제공된다. 행 번호는 0부터 시작한다. 오류 뒤에도 다음 요청을 보낼 수 있다.

| 요청 | 주요 필드 | 의미 |
|---|---|---|
| `describe` | 없음 | 현재 스키마·행 수·버전·계획·사실 이름 |
| `certify` | `fact`, `table`, `predicate` | 행 단위 조건을 등록하고 현재 키별 참·거짓 판정 생성 |
| `explain_fact` | `fact`, 선택적 `key` | 의존 열·보존 규칙·검사 통계와 개별 근거 확인 |
| `certify_total` | `fact`, `sums`, `predicate` | 여러 테이블 합계의 관계를 등록하고 송금 보존 규칙을 증명 |
| `check_total` | `fact`, 선택적 `mode` | 현재 합계와 판정을 반환한다. `checked`는 전체를 다시 합산해 대조한다. |
| `derive` | `fact`, `predicate`, `premises`, 선택적 `alternatives`, `agent` | 기존 조건에서 새 조건을 증명해 공유 그래프에 등록 |
| `proof_values` | `facts`, 선택적 `mode` | 한 버전에서 여러 사실의 현재 판정을 한꺼번에 읽기 |
| `proof_graph` | 선택적 `format` | 개념·의존 관계·근거를 JSON 또는 JSON-LD로 조회 |
| `ingest` | `table`, `rows` | 외부 JSON 배열 전체를 검사한 뒤 한 번에 추가 |
| `prepare` | `plan`, `query`, 선택적 `strict` | 행을 읽지 않고 컴파일, 증명, 범위 추론 |
| `explain` | `plan` | 후보별 판단, 남는 검사, 두 버전의 실행 코드 |
| `run` | `plan`, 선택적 `args`, `mode`, `profile`, `limit` | 준비된 계획 실행 및 세션 내부 결과 보관 |
| `records` | `table` | 저장된 행 전체를 JSON으로 복사 |
| `prepare_transaction` | `plan`, `transaction` | 두 계좌의 송금 계약을 검증하고 등록 |
| `transact` | `plan`, `request_id`, `source`, `destination`, `amount` | 송금 실행. 응답의 `value.status`로 커밋·거절·기존 영수증 반환을 구분 |
| `audit`, `history` | `table` | 원장 재검증 또는 커밋된 영수증 조회 |

`mode`는 기본 `verified` 또는 비교용 `checked`다. `profile:true`이면 `hits` 배열이 `explain.sites`와 같은 순서로 검사 횟수를 보여 준다. `limit`은 응답에 복사할 최대 행 수이며 기본값은 20이다. 실제 처리와 다음 단계의 입력에는 결과 전체가 쓰인다.

컴파일할 때 `@eligible`은 앞에서 정의된 계획의 출력 타입을, 실행할 때는 그 계획에서 가장 최근에 성공한 불변 결과를 가리킨다. 계획 이름은 재정의할 수 없다. 실패한 요청은 이전에 성공한 결과를 교체하지 않으므로 에이전트는 `ok`를 확인한 뒤 다음 단계로 넘어가야 한다. 세션 외부로 복사한 JSON을 수정해도 내부 결과는 변하지 않는다.

### 질의 문법

```json
{
  "from": "@eligible",
  "params": {"fee": "Fee"},
  "requires": ["gross - locked >= fee"],
  "select": {"id": "id", "net": "gross - locked - fee", "fee": "fee"},
  "returns": {"net": "Money"}
}
```

- `from`은 테이블이나 앞선 계획의 결과다. `where`는 필터다. `requires`는 조건에 맞지 않으면 해당 단계 전체를 중단하는 계약이다. 비교식 배열은 모두 참이어야 한다.
- `select`는 새 열 이름과 식의 대응이다. `returns`는 선택한 열에 요구하는 타입이다. `into`를 지정하면 대상 테이블의 필드와 행 규칙을 출력 계약으로 쓴다.
- `set`은 현재 기본 테이블에서 키 이외의 열을 동시에 갱신한다. 각 식은 갱신 전 행 기준이다. `ensures`는 기존 열과 `new_열이름`을 비교한다. 예를 들어 `new_refunded == refunded + amount`는 한도와 별개로 요청액이 정확히 반영됐는지를 명시한다.
- 식에는 이름, 정수 상수, 괄호, 단항 음수, 덧셈, 뺄셈과 한 번의 비교를 쓸 수 있다. 서로 다른 단위의 덧셈·비교는 컴파일 오류다. 숫자 리터럴은 문맥의 단위를 따른다. 중간 계산은 임의 정밀도 정수이고 저장 필드와 선언한 타입은 64비트 부호 있는 정수 범위 안에 있다. JSON 클라이언트에서도 큰 정수의 정밀도를 유지해야 한다.
- `strict:true`는 증명되지 않은 행별 계약이 있으면 준비를 거절한다. 인수 검사, 키 중복, 스냅샷 버전 검사와 필터는 그대로 남는다. 일반 모드는 증명되지 않은 조건을 실행 코드에 넣는다. 가능한 입력이 없거나 항상 실패하는 계약은 두 모드 모두 거부한다.

## 4. 검증과 측정의 원리

1. 열의 타입과 행 규칙, 인수의 타입, 필터를 전제 `Γ`에 넣는다. 이전 계획을 참조하면 이전의 기호식과 사실을 그대로 가져온다. 단계별 인수는 이름이 같아도 별개의 변수다.
2. 조건 `C`에 대해 Z3로 `Γ ∧ ¬C`를 검사한다. 만족 불가능한 경우에만 검사 코드를 제거한다. 위반 예가 있으면 반례를 반환한다. 결론이 나지 않으면 생략하지 않는다.
3. 증명된 조건과 실행 중 확인을 통과해야 하는 조건 모두 이후 단계에서는 전제로 쓸 수 있다. 실패한 행은 이후 단계로 전달되지 않는다. 범위 최적화 결과는 표시용이며 이후 증명의 근거는 전체 식이다.
4. 동일한 제한식에서 Z3 식과 실행 코드용 위치 기반 식을 함께 생성한다. 입력한 문자열을 그대로 실행하지 않는다. 준비한 계획을 반복 실행할 때 Z3를 다시 호출하지 않는다.
5. 단계별 행 검사는 계측한 실행 코드에서 직접 센다. 외부 필드·행 규칙·키·인수 검사는 성공한 입력 개수와 규칙 수로 계산한다. 검사 하나는 명세 조건 하나이며 CPU 명령 하나와 다르다. JSON/객체 구조 검사, 쿼리 필터, 버전 확인, 파일 I/O는 횟수에서 제외한다.
6. 시간 측정은 별도 비계측 실행에서 한다. 1회씩 예열한 뒤 실행 순서를 번갈아 새 인메모리 DB에서 같은 데이터를 처리한다. 외부 응답용 행 복사와 파일 I/O는 제외하고 내부 결과 구체화와 메모리 테이블 반영은 포함한다. 반복별 나노초 측정값도 JSON에 남긴다.

## 5. 신뢰 범위

- 하나의 DB 인스턴스를 여러 스레드가 공유할 수 있다. 송금 계산은 동시에 진행하고 커밋과 일반 질의는 직렬화한다. 파일은 한 소유자가 잠그고, 변경 시 임시 파일에 전체 스냅샷을 쓴 후 동기화하고 원자적으로 교체한다. 각 `ingest`, 쓰기 `run` 또는 `transact`가 원자성의 단위다. 여러 요청을 한꺼번에 롤백하지 않는다.
- 읽기 결과는 이전 시점 값으로 재사용할 수 있다. 그 결과를 이용해 쓰려면 DB 버전과 일치해야 한다. 관계없는 테이블의 변경도 기존 결과에 기반한 쓰기를 차단하는 보수적 정책이다.
- 신뢰하는 부분은 스키마 작성자, 명세, Z3, 식의 번역, Python 실행기와 저장 엔진이다. 엔진 전체의 무결성이나 변환기의 정확성을 수학적으로 증명하지 않았다. 테스트는 모델과 실제 실행 사이의 차이를 찾기 위한 별도 수단이다.
- 인증·인가, 운영자에 의한 파일 변경 방어, 다중 프로세스 쓰기, 외부 조인·NULL, 일반 SQL과 네트워크 서비스는 범위 밖이다. 외부의 실제 수납 여부나 승인 권한을 이 숫자 타입만으로 확인할 수 없다. 예제 인터페이스를 신뢰하지 않는 에이전트에 그대로 노출하지 않는다.

코드는 [타입과 식](vdb/model.py), [컴파일러](vdb/compiler.py), [저장 및 실행 엔진](vdb/engine.py), [JSONL 인터페이스](vdb/__main__.py), [테스트](tests/test_vdb.py), [실험](bench.py)에서 확인할 수 있다.
