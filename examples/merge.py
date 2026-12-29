"""Run python -m examples.merge at the repository root."""
from copy import deepcopy
import json

from examples.evolution import model, rows
from vdb import Database


def author(agent, label, rule):
    # Each author sees only the initial model, never the next author's work.
    source = deepcopy(model)
    source["invariants"][label] = rule
    return dict(agent=agent, base_version=1, ontology=source)


def proposals():
    return [
        author("risk","limit",{"each":"Account", "assert":"held <= 20"}),
        author("audit","limit",{"each":"Account", "assert":"21 > held"}),
        author("funding","cushion",{"assert":"sum(Reserve.amount) >= sum(Claim.amount) + 320"}),
        author("ops","floor",{"assert":"sum(Account.held) >= 400"}),
        author("cover","margin",{"assert":"sum(Reserve.amount) >= sum(Claim.amount) + sum(Account.held)"}),
        author("budget","cap",{"assert":"sum(Reserve.amount) <= sum(Claim.amount) + 350"}),
        author("treasury","buffer",{"assert":"sum(Reserve.amount) >= sum(Claim.amount) + 100"})
    ]


def main():
    with Database(ontology=model) as db:
        db.seed(rows)
        group = proposals()
        preview = db.plan_merge(group, expected_version=1)
        print("컴파일 통과", preview["selected"])
        result = db.merge_ontology(group, expected_version=1)
        print("적용한 버전", result["version"], "참여자", result["selected"])
        print("공유한 규칙", result["coalesced"])
        print("보류 사유", json.dumps(result["conflicts"], indent=2))
        print("송금", db.transact("pay", "demo", 1, 2, 100)["status"])
        print("계좌 총액", db.audit("Account")["current_total"])


if __name__ == "__main__":
    main()
