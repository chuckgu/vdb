"""Run python -m examples.repair to compare two plans under the same new rule."""
from examples.context import actor, model
from vdb import Database


def basis(*goals):
    return {"policies": {"basis": dict(organization="market", roles=["analysis"], topic="매출",
                                       goals=list(goals), mode="required", valid=[35,90])}}


def demo(db):
    text, month = "이번 달 매출", [10,20]
    ctx = actor("yeon","close",day=32)
    choices = db.resolve_request(text,month,context=ctx)["choices"]
    reply = next(x["answer"] for x in choices if x["answer"]["goal"] == "shippedSales")
    db.record_request("choice",text,ctx,55,month,answer=reply,reuse=True)
    db.update_context(basis("shippedSales"),1,mode="repair")
    for task in ("close","adHoc"):
        db.prepare_request(task,text,month,context=actor("yeon",task))
    result = db.update_context(basis("shippedSales","paymentGross"),2,mode="repair")
    for task in ("close","adHoc"):
        print(task,result["repair"]["plans"][task])
        print(db.resolve_request(text,month,context=actor("yeon",task))["status"])
    assert result["plans"] == ["adHoc"]
    return result


def extend(db):
    """Same new goal, with and without grouping by a date."""
    ctx = actor("yeon")
    db.update_context(basis("shippedSales"),1,mode="repair")
    db.prepare_request("total","배송 매출",context=ctx)
    db.prepare_request("daily","일별 배송 매출",context=ctx)
    edit = basis("shippedSales","shippedByOrderDay")
    result = db.update_context(edit,2,mode="repair")
    proofs = result["repair"]["plans"]
    assert proofs["total"]["derived"] == ["shippedByOrderDay"]
    assert result["plans"] == ["daily"]
    assert db.resolve_request("일별 배송 매출",context=ctx)["status"] == "clarify"
    return proofs


if __name__ == "__main__":
    with Database(ontology=model) as db:
        demo(db)
    with Database(ontology=model) as db:
        print(extend(db))
