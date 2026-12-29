"""Paired context ablation. The previous 75 gold decisions are never passed to
the compiler. Only a pending clarification may consume a simulated reply.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from bench_ambiguity import OUTPUT as PREVIOUS, cases, oracle
from bench_intent import check, execute, snapshot
from examples.ambiguity import model as original
from examples.context import actor, model, replay_history, seed
from vdb import Database, DBError

OUTPUT = Path(__file__).parent / "results/context.json"
STAGES = ("previous", "role", "policy", "report", "history")


def sessions():
    # Fixed, synthetic job assignments, keyed by the previous question index.
    # Repeated contexts with different intended answers are deliberate.
    support = actor("kim", "support")
    planning = actor("kim", "planning")
    def report(label):
        return actor("kim", report=label)
    assignments = {
        0: ["woori", support],
        3: ["sora", report("orderCohort"), "jun", "min"],
        4: ["sora", "park", "park"],
        5: ["jun", actor("kim", "close")],
        6: ["jin", actor("kim", "allocation")],
        7: ["sora", "woori"],
        9: ["min"],
        10: [planning, planning],
        11: ["jun", "min"],
        12: ["jun"],
        17: ["lee", "lee"],
        18: ["woori", report("refundCohort")],
        19: [support, support],
        26: ["sora", actor("kim", "pricing")],
        27: [report("dailyDelivery"), "hye"],
        28: [planning, planning],
        35: [report("stockCount"), "dual"],
        38: ["sora", report("paidStates")],
        39: [actor("kim", "launch"), "woori"],
        42: [report("grossPayments"), "woori"],
        45: ["dual"]*4,
        46: ["sora", "jun", "min"],
        47: [support, "yeon"],
    }
    for i, case in enumerate(cases()):
        contexts = assignments.get(i, ["yeon"])
        for user, acceptable in zip(contexts, case["gold"], strict=True):
            binding = actor(user) if isinstance(user, str) else user
            yield dict(index=i, text=case["text"], month=case["month"], slots=case["slots"],
                       binding=binding, acceptable=acceptable, decisions={})


def schema(stage):
    if stage == "previous":
        return original
    doc = deepcopy(model)
    c = doc["workflow"]["context"]
    if stage == "role":
        c["policies"] = {}
    if stage in ("role", "policy"):
        c["reports"] = {}
    if stage != "history":
        c["history"] = {}
    return doc


def assess(db, stage, row, n):
    ctx = deepcopy(row["binding"])
    if stage == "previous":
        ctx = None
    elif stage in ("role", "policy"):
        ctx.pop("report", None)
    args = dict(text=row["text"], month=row["month"], context=ctx)
    result = db.resolve_request(**args)
    check(result["status"] in ("resolved", "clarify"), ("did not resolve or ask", stage, row))
    asks = result["status"] == "clarify"
    options = [c["answer"]["goal"] for c in result.get("choices", [])]
    reply = None
    if asks:
        replies = [c["answer"] for c in result["choices"] if c["answer"]["goal"] in row["acceptable"]]
        check(len(replies) == 1, ("missing intended choice", row))
        reply = replies[0]
    prepared = db.prepare_request(f"q{n}", answer=reply, **args)
    chosen = prepared["intent"]
    check(chosen == dict(goal=chosen["goal"], **row["slots"]), "slot mutation")
    if stage == "history":
        row.update(context=result["context"], groups=result["classes"], query=prepared["query"],
                   question=result.get("question"))
    return dict(asked=asks, options=options, reason=prepared["reason"], goal=chosen["goal"])


def naive_history(row, topics):
    """Unsafe comparison only. Ignores task, time, scope and consent."""
    prior = row["decisions"]["report"]
    if prior["asked"]:
        history = model["workflow"]["context"]["history"]
        for key, event in reversed(list(history.items())):
            k = event["intent"]["goal"]
            if (event["context"]["user"] == row["binding"]["user"]
                    and topics[key] == row["context"]["topic"] and k in prior["options"]):
                return dict(asked=False, options=[], reason="recent", goal=k, source=key)
    return prior


def indistinguishable(rows):
    # A deterministic choice for one observable input must be the same for
    # every user session in that bucket. Count the best possible fixed choice.
    buckets = defaultdict(list)
    for n, row in enumerate(rows):
        visible = [row["text"], row["month"], row["binding"]]
        buckets[json.dumps(visible, sort_keys=True)].append(n)
    groups = []
    for indexes in buckets.values():
        correct = Counter(k for i in indexes for k in rows[i]["acceptable"])
        errors = len(indexes) - max(correct.values())
        if errors:
            check(all(rows[i]["decisions"]["history"]["asked"] for i in indexes), "unsafe guess")
            groups.append(dict(sessions=indexes, min_errors=errors))
    return dict(groups=groups, total=sum(len(g["sessions"]) for g in groups),
                min_errors=sum(g["min_errors"] for g in groups))


def tally(rows, stage):
    stats = Counter()
    for row in rows:
        d = row["decisions"][stage]
        wrong = d["goal"] not in row["acceptable"]
        stats.update(total=1, questions=int(d["asked"]), automatic=int(not d["asked"]),
                     wrong=int(wrong), wrong_automatic=int(wrong and not d["asked"]),
                     options=len(d["options"]))
    return dict(stats)


def safeguards():
    checks = {}
    with Database(ontology=model) as db:
        def probe(label, text, ctx, expected, **kwargs):
            try:
                result = db.resolve_request(text, context=ctx, **kwargs)
                status = result.get("context", {}).get("blocked", result["status"])
            except DBError as exc:
                status = exc.error["code"]
            check(status == expected, (label, status))
            checks[label] = status
        probe("다른 사용자", "상품별 재고", actor("yeon","allocation"), "clarify")
        probe("다른 업무", "상품별 재고", actor("kim","planning"), "clarify")
        probe("동의 만료일", "상품별 재고", actor("kim","allocation",50), "clarify")
        probe("확인 이전 날짜", "상품별 재고", actor("kim","allocation",31), "clarify")
        probe("조회 대상 변경", "상품 2 상품별 재고", actor("kim","allocation"), "clarify")
        probe("기간 변경", "이번 달 배송 매출", actor("kim","pricing"), "clarify", month=[20,30])
        probe("기본값 충돌", "매출", actor("dual"), "clarify")
        probe("재사용 미동의", "상품 1 일별 배송 매출", actor("kim","planning"), "clarify")
        probe("필수 규칙 위반", "접수 주문 건수", actor("woori"), "incompatible_requirements")
        probe("보고서 기간 불일치", "이번 달 고객별 매출", actor("kim",report="orderCohort"),
              "report_scope", month=[20,30])
        probe("보고서 만료", "결제액", actor("kim",day=90,report="grossPayments"), "expired_report")
        probe("다른 조직 보고서", "결제액", actor("outside",report="grossPayments"), "context")
        probe("보고서와 필수 규칙 충돌", "결제액", actor("woori",report="grossPayments"),
              "incompatible_requirements")
        check(not db._plans, "probes installed plans")
    return checks


def experiment():
    history = replay_history()
    check(history == model["workflow"]["context"]["history"], "history provenance")
    baseline = json.loads(PREVIOUS.read_text())
    rows = list(sessions())
    checked = 0
    for stage in STAGES:
        with Database(ontology=schema(stage)) as db:
            if stage == "previous":
                prior_questions = sum(db.resolve_request(h["text"], h["month"])["status"] == "clarify"
                                      for h in history.values())
            if stage == "history":
                topics = {k: db._workflow.language.parse(h["text"], h["month"])[-1]
                          for k, h in model["workflow"]["context"]["history"].items()}
            with patch.object(db, "_data", None):
                for n, row in enumerate(rows):
                    row["decisions"][stage] = assess(db, stage, row, n)
            seed(db)
            data = snapshot(db)
            for n, row in enumerate(rows):
                chosen = row["decisions"][stage]["goal"]
                actual = execute(db, f"q{n}")
                expected = oracle(data, dict(goal=chosen, **row["slots"]))
                check(actual == expected, (n, stage, "execution"))
                if stage == "history":
                    row["result"] = actual
                checked += 1
    saved = Counter()
    for row in rows:
        old = baseline["cases"][row["index"]]
        check(old["text"] == row["text"] and old["asks"]["proof"] == row["decisions"]["previous"]["asked"]
              and row["acceptable"] in old["gold"], "different previous task")
        row["decisions"]["unchecked"] = naive_history(row, topics)
        if old["asks"]["proof"] and not row["decisions"]["history"]["asked"]:
            saved[next(s for s in STAGES if not row["decisions"][s]["asked"])] += 1
    scores = {k: tally(rows, k) for k in (*STAGES, "unchecked")}
    check(scores["previous"]["total"] == baseline["policies"]["proof"]["requests"], "total")
    check(scores["history"]["wrong"] <= scores["previous"]["wrong"], "increased errors")
    checks = safeguards()
    # Each recorded event came from a real pending question in replay_history.
    # The last count is a sensitivity calculation, not an observed extra prompt.
    cost = dict(prior=len(history), opted_in=sum(h["reuse"] for h in history.values()),
                previous=prior_questions + scores["previous"]["questions"],
                bundled=len(history) + scores["history"]["questions"],
                separate=2*len(history) + scores["history"]["questions"])
    return dict(scores=scores, saved=saved, checked=checked, safeguards=checks,
                collisions=indistinguishable(rows), history_cost=cost, sessions=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = experiment()
    print(json.dumps({k:v for k,v in result.items() if k != "sessions"}, ensure_ascii=False, indent=2))
    if args.check:
        check(json.loads(OUTPUT.read_text()) == result, "benchmark changed")
    else:
        OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
