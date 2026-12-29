"""Run python -m examples.context_graph."""
from copy import deepcopy

from examples.context import actor, model, seed
from vdb import Database


def scenarios():
    """Five independent edits to the same initial context."""
    c = model["workflow"]["context"]
    role = deepcopy(c["roles"]["analysis"])
    role["defaults"]["재고"] = ["stockOnHand"]
    cohort = deepcopy(c["reports"]["orderCohort"])
    cohort["intent"]["goal"] = "shippedSales"
    cohort["query"]["where"] = ["status == 3", "shippedDay >= 10", "shippedDay < 20"]
    return {
        "assignment":{"users":{"sora":dict(c["users"]["sora"],roles=["merchandising"])}},
        "role":{"roles":{"analysis":role}},
        "policy":{"policies":{"netRevenue":dict(c["policies"]["netRevenue"],goals=["paymentGross"])}},
        "newPolicy":{"policies":{"dispatchBasis":dict(organization="market",roles=["analysis"],
            topic="매출", goals=["shippedSales","shippedByOrderDay"],mode="default",valid=[40,90])}},
        "report":{"reports":{"orderCohort":cohort}},
    }


if __name__ == "__main__":
    with Database(ontology=model) as db:
        stock = actor("kim","allocation")
        sales = actor("kim","pricing")
        db.prepare_request("stock","상품별 재고",context=stock)
        db.prepare_request("sales","이번 달 배송 매출",month=[10,20],context=sales)
        graph = db.proof_graph()["context"]
        print(graph["nodes"]["decision:sales"])
        patch = scenarios()["newPolicy"]
        print(db.update_context(patch,graph["revision"],dry_run=True))
        print(db.update_context(patch,graph["revision"]))
        print(db.resolve_request("이번 달 배송 매출",month=[10,20],context=sales)["question"])
        seed(db)
        print(db.run("stock")["rows"])
