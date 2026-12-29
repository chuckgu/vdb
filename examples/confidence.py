"""Run from the repository root with python -m examples.confidence."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from bench_commits import Database, PAY, SCHEMA
from bench_payback import AGENTS, PROFILES, WINDOW, history, workload


def main():
    # Only the client controls the grouping. The DB sees completed requests.
    rows,streams = workload(PROFILES["bursts"],seed=27238)
    with Database(SCHEMA) as db:
        db.prepare_transaction("pay",PAY)
        db.ingest("accounts",rows)
        db.enable_commits("pay",partitions=8,adaptive=True,window=WINDOW,
                          migration="auto",calibrate=True,timing="confidence",
                          access=history("communities",512))
        gate = Barrier(AGENTS,timeout=30)

        def send(i):
            for _,batch in streams[i]:
                gate.wait()
                result = db.transact_many("pay",batch,agent=f"client-{i}")
                if result["profile"]["committed"] != len(batch):
                    raise RuntimeError("missing approval")

        with ThreadPoolExecutor(max_workers=AGENTS) as pool:
            list(pool.map(send,range(AGENTS)))
        state = db.explain("pay")["adaptive"]
        policy = state["payback"]
        print("완료 송금   신뢰도  표본   원래 제안 → 실행 결정")
        for d in policy["decisions"]:
            print(f'{d["at"]:9,d}   {d["confidence"]:5.1%}   {d["support"]:2}    '
                  f'{d["proposal"]} → {d["action"]} ({d["reason"]})')
        cf = policy["confidence"]
        print("기존 전략 복귀",cf["fallbacks"],"실제 대기 취소",cf["overrides"],"전환",state["epoch"])
        print("원장 감사",db.audit("accounts"))


if __name__=="__main__":
    main()
