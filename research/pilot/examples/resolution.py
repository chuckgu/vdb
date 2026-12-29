"""Run python -m examples.resolution from the repository root."""
from copy import deepcopy
from examples.evolution import model, rows
from vdb import Database

GAP = "sum(Reserve.amount) - sum(Claim.amount)"


def proposals():
    requests = []
    for agent, preferred, lo, hi, floor in [
        ("risk",240,220,300,230), ("treasury",280,240,320,240)
    ]:
        source = deepcopy(model)
        source["invariants"]["coverage"] = {"assert": f"{GAP} >= {preferred}"}
        requests.append(dict(agent=agent, base_version=1, ontology=source, objectives={
            "coverage": {"min":lo, "max":hi, "must":[f"{GAP} >= {floor}"]}
        }))
    return requests


def main():
    with Database(ontology=model) as db:
        db.seed(rows)
        group = proposals()
        plan = db.plan_resolution(group, expected_version=1)
        print("정책만으로 계산한 값", plan["resolution"]["settings"]["coverage"]["chosen"])
        db.run("edit_Reserve_amount", {"targetId":1, "newValue":10250})
        result = db.resolve_ontology(group, expected_version=1)
        proof = result["resolution"]
        print("현재 준비금까지 반영한 값", proof["settings"]["coverage"]["chosen"])
        print("목적 증명 수", proof["proved_goals"])
        print("선호값과의 차이", proof["cost"])
        print("정책 버전", result["version"], "참여자", result["selected"])
        print("송금", db.transact("pay", "demo", 1, 2, 100)["status"])
        print("계좌 총액", db.audit("Account")["current_total"])


if __name__ == "__main__":
    main()
