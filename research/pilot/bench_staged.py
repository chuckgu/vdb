"""Compare automatic placement with global and partition-local publication."""
import argparse
import json
import platform
from pathlib import Path
from statistics import median

from bench_adaptive import AGENTS, CASES, ROOT, WINDOW, history, library, traffic, trial, verify

MODES = ("global", "staged")


def compare(case, rounds, trials, offset):
    access = history("communities", 512)
    inputs = traffic(case, rounds)
    runs = {mode: [] for mode in MODES}
    orders = []
    for mode in MODES:
        trial(traffic(case, 64), True, access, migration=mode)
    for i in range(trials):
        order = MODES[::-1] if (i+offset)%2 else MODES
        orders.append(order)
        for mode in order:
            runs[mode].append(trial(inputs, True, access, migration=mode))
        verify(runs["global"][-1]["final"] == runs["staged"][-1]["final"], "unequal final ledgers")
        print(case, i+1, *[(mode, r[-1]["monitor"]["epoch"],
                            round(r[-1]["stages"]["post"]["commit_wait_ns"]),
                            round(r[-1]["stages"]["post"]["requests_s"])) for mode,r in runs.items()],
              flush=True)
    summary = {m: {k: {key: median(row["stages"][k][key] for row in rows)
                       for key in fields} for k, fields in rows[0]["stages"].items()}
               for m,rows in runs.items()}
    return dict(runs=runs, orders=orders, summary=summary)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=4096)
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--output", type=Path, default=Path("results/staged.json"))
    args = parser.parse_args()
    if min(args.rounds,args.trials) < 1:
        parser.error("positive rounds and trials required")
    library()
    data = dict(python=platform.python_version(), agents=AGENTS, rounds=args.rounds, trials=args.trials,
                window=WINDOW, step_rows=256, cases={
                    case:compare(case,args.rounds,args.trials,i) for i,case in enumerate(CASES)})
    path = ROOT / args.output
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2)+"\n")


if __name__ == "__main__":
    main()
