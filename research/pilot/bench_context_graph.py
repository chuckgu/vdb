"""Compare full versus dependency-directed revalidation on identical warm workloads."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

import z3

from bench_context import OUTPUT as PREVIOUS, sessions
from bench_ambiguity import oracle
from bench_intent import check, execute, snapshot
from examples.context_graph import scenarios, model, seed
from vdb import Database

OUTPUT = Path(__file__).parent / "results/context_graph.json"

# Independent business labels for the affected sessions. Order and shipping
# dates remain interchangeable for the two all-time, non-daily requests.
OVERRIDES = {
    "assignment": {4:"shippedByOrderDay", 40:"shippedByOrderDay"},
    "role": {14:"stockOnHand"},
    "policy": {7:"paymentGross",22:"paymentGross",72:"paymentGross"},
    "newPolicy": {},
    "report": {5:"shippedSales"},
}


def request(row):
    return dict(text=row["text"], month=row["month"], context=row["binding"])


def fixture():
    old = json.loads(PREVIOUS.read_text())["sessions"]
    rows = list(sessions())
    with Database(ontology=model) as db:
        for i,(row,saved) in enumerate(zip(rows,old,strict=True)):
            check(all(row[k] == saved[k] for k in ("text","binding","month","acceptable")), i)
            r = db.resolve_request(**request(row))
            row["pending"] = r["status"] == "clarify"
            check(row["pending"] == saved["decisions"]["history"]["asked"], ("before",i))
            if not row["pending"]:
                check(r["intent"]["goal"] in row["acceptable"],i)
        # This cache holds only pure query analysis, never a decision, an
        # approval or an installed plan. Each trial starts with a private copy.
        cache = deepcopy(db._workflow.language.cache)
    return rows, cache


def measure(which, changes, mode, rows, cache):
    with Database(ontology=model) as db:
        db._workflow.language.cache = deepcopy(cache)
        installed = {i for i,r in enumerate(rows) if not r["pending"]}
        for i in sorted(installed):
            db.prepare_request(f"p{i}", **request(rows[i]))
        seed(db)
        before = {k: db._plans[k] for k in db._plans}
        pending, decisions, rerun = {}, {}, []
        checks = 0
        original = z3.Solver.check
        def counted(s, *args, **kwargs):
            nonlocal checks
            checks += 1
            return original(s, *args, **kwargs)
        # No responses, row reads, query executions or data setup in the timer.
        with patch.object(z3.Solver,"check",counted), patch.object(db,"_data",None):
            start = perf_counter_ns()
            update = db.update_context(changes,1,mode=mode)
            published = perf_counter_ns()
            for i,row in enumerate(rows):
                label = f"p{i}"
                if label in db._plans:
                    check(db._plans[label] is before[label], "unexpected recompilation")
                    decisions[i] = db._plans[label].business["intent"]["request"]
                    continue
                r = db.resolve_request(**request(row))
                if i in installed:
                    rerun.append(i)
                if r["status"] == "clarify":
                    pending[i] = r["choices"]
                else:
                    check(r["status"] == "resolved", (which,i,r["status"]))
                    decisions[i] = db.prepare_request(label,**request(row))["intent"]
            finished = perf_counter_ns()
        check(set(update["plans"]) == {f"p{i}" for i in rerun}, "missed invalidation")
        errors = 0
        data = snapshot(db)
        for i,row in enumerate(rows):
            goal = OVERRIDES[which].get(i)
            accepted = [goal] if goal else row["acceptable"]
            if i in pending:
                answers = [x["answer"] for x in pending[i] if x["answer"]["goal"] in accepted]
                check(len(answers) == 1, (which,i,"missing answer"))
                decisions[i] = db.prepare_request(f"p{i}",answer=answers[0],**request(row))["intent"]
            choice = decisions[i]
            errors += int(choice["goal"] not in accepted)
            check(choice == dict(goal=choice["goal"],**row["slots"]), (which,i,"slots"))
            check(execute(db,f"p{i}") == oracle(data,choice), ("incorrect rows",which,i))
        db.audit_workflow()
        check(errors == 0, ("wrong intent",which,mode,errors))
        return dict(update=update, questions=sorted(pending), extra=sorted(set(pending)&installed),
                    intents=[decisions[i]["goal"] for i in range(len(rows))], wrong=errors,
                    checks=checks, publish_ns=published-start, total_ns=finished-start)


def combine(trials):
    fixed = [{k:v for k,v in t.items() if k not in ("publish_ns","total_ns")} for t in trials]
    check(all(t == fixed[0] for t in fixed), "non-deterministic decisions")
    return dict(fixed[0], samples=[dict(publish_ns=t["publish_ns"],total_ns=t["total_ns"])
                                   for t in trials])


def totals(runs, mode):
    results = [v[mode] for v in runs.values()]
    times = [sum(samples) for samples in zip(*[[v["total_ns"] for v in r["samples"]] for r in results])]
    return dict(questions=sum(len(r["questions"]) for r in results), extra=sum(len(r["extra"]) for r in results),
                plans=sum(len(r["update"]["plans"]) for r in results),
                reports=sum(len(r["update"]["rechecked_reports"]) for r in results),
                retained=sum(r["update"]["retained_plans"] for r in results),
                checks=sum(r["checks"] for r in results), wrong=sum(r["wrong"] for r in results),
                median_ms=round(median(times)/1e6,3), samples_ms=[round(t/1e6,3) for t in times])


def experiment(repeats):
    rows, cache = fixture()
    modes = ("full","incremental")
    edits = scenarios()
    raw = {k:{m:[] for m in modes} for k in edits}
    for j in range(repeats):
        for n,(key,change) in enumerate(edits.items()):
            for mode in (modes if (j+n)%2 == 0 else reversed(modes)):
                result = measure(key,change,mode,rows,cache)
                raw[key][mode].append(result)
                print(j+1,key,mode,len(result["extra"]),result["checks"],
                      round(result["total_ns"]/1e6,2),"ms",flush=True)
    runs = {k:{m:combine(r[m]) for m in modes} for k,r in raw.items()}
    for k,run in runs.items():
        check(run["full"]["intents"] == run["incremental"]["intents"], (k,"different goals"))
    return dict(requests=len(rows), pending=sum(r["pending"] for r in rows), repeats=repeats,
                runs=runs, totals={m:totals(runs,m) for m in modes})


def stable(result):
    return {k:{m:{field:value for field,value in case.items() if field != "samples"}
               for m,case in row.items()} for k,row in result["runs"].items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats",type=int)
    parser.add_argument("--check",action="store_true")
    args = parser.parse_args()
    count = args.repeats if args.repeats is not None else (1 if args.check else 3)
    check(count > 0, "positive repeats required")
    result = experiment(count)
    print(json.dumps(result["totals"],indent=2))
    if args.check:
        check(stable(json.loads(OUTPUT.read_text())) == stable(result),"results changed")
    else:
        OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
