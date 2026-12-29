"""Run python -m examples.ambiguity."""
import json
from pathlib import Path

from examples.intent import seed
from vdb import Database

model = json.loads(Path(__file__).with_name("ambiguity_ontology.json").read_text())

if __name__ == "__main__":
    with Database(ontology=model) as db:
        auto = db.prepare_request("allRefunds", "전체 기간 고객별 환불액")
        print(auto["reason"], auto["classes"])
        text = "10일부터 19일까지 고객별 환불액 보여줘"
        preview = db.resolve_request(text)
        print(preview["question"])
        for option in preview["choices"]:
            print(option["label"], option["answer"]["goal"])
        print(json.dumps(preview["comparisons"], ensure_ascii=False, indent=2))
        # Simulate an explicit reply choosing the original payment date.
        answer = next(c["answer"] for c in preview["choices"]
                      if c["answer"]["goal"] == "refundByPayment")
        db.prepare_request("refundsByPaidDay", text, answer=answer)
        seed(db)
        print(db.run("allRefunds")["rows"])
        print(db.run("refundsByPaidDay")["rows"])
