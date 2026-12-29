"""Run with python -m examples.evolution from the repository root."""
from copy import deepcopy
import json
from pathlib import Path

from vdb import Database, DBError

HERE = Path(__file__).resolve().parent
model = json.loads((HERE/"ontology.json").read_text())
rows = json.loads((HERE/"ontology.jsonl").read_text().splitlines()[1])["data"]


def main():
    with Database(ontology=model) as db:
        db.seed(rows)
        updated = deepcopy(model)
        rule = updated["invariants"]["cushion"]
        rule["assert"] = rule.pop("observe")
        plan = db.plan_ontology(updated)
        print("합계 규칙의 변화", plan["aggregate"]["relation"])
        print("기존 규칙만으로 보장할 수 없는 예", plan["aggregate"]["old_implies_new"])
        preview = db.evolve(updated, expected_version=plan["version"], dry_run=True)
        print("실제 장부 사전 검사", preview["work"])

        # The data can change between a preview and a publication attempt.
        db.run("edit_Reserve_amount", {"targetId": 1, "newValue": 10199})
        try:
            db.evolve(updated, expected_version=plan["version"])
        except DBError as error:
            if error.error["code"] != "invariant":
                raise
            print("변경 거절", error.error["violations"], "유지된 버전", db.ontology_plan()["version"])
        else:
            raise AssertionError("Insufficient reserves accepted")
        db.run("edit_Reserve_amount", {"targetId": 1, "newValue": 10200})
        result = db.evolve(updated, expected_version=plan["version"])
        print("새 버전", result["version"], "재사용한 합계", result["work"]["reused_sums"])
        print("새 정책의 근거", result["proofs"]["cushion"])
        print("송금 결과", db.transact("pay", "demo-payment", 1, 2, 500)["status"])
        print("총액", db.audit("Account")["current_total"])


if __name__ == "__main__":
    main()
