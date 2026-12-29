"""Run from the project root with python -m examples.payback."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from bench_commits import Database, PAY, SCHEMA
from bench_payback import AGENTS, PROFILES, WINDOW, history, workload


def main():
    rows, streams = workload(PROFILES["mixed"], seed=27137)
    with Database(SCHEMA) as db:
        db.prepare_transaction("pay", PAY)
        db.ingest("accounts", rows)
        db.enable_commits("pay", partitions=8, adaptive=True, window=WINDOW,
                          migration="auto", calibrate=True, timing="payback",
                          access=history("communities",512))
        gate = Barrier(AGENTS, timeout=30)

        def send(i):
            for _, batch in streams[i]:
                gate.wait()
                result = db.transact_many("pay", batch, agent=f"agent-{i}")
                if result["profile"]["committed"] != len(batch):
                    raise RuntimeError("missing approval")

        with ThreadPoolExecutor(max_workers=AGENTS) as pool:
            list(pool.map(send, range(AGENTS)))
        state = db.explain("pay")["adaptive"]
        print("완료 송금    예상 절감     계획+이동     결정")
        for d in state["payback"]["decisions"]:
            print(f'{d["at"]:9,d}  {d["savings_ns"]/1e6:8.3f} ms  '
                  f'{(d["plan_ns"]+d["move_ns"])/1e6:8.3f} ms  {d["action"]}')
        print("계획",state["plans"],"전환",state["epoch"],"승인 후속 검사",db.audit("accounts"))


if __name__ == "__main__":
    main()
