"""Try python -m examples.freedom from the repository root."""
from copy import deepcopy

from examples.resolution import GAP, model, rows
from vdb import Database, DBError

PLANS = ["pay", "edit_Reserve_amount"]


def proposals():
    group = []
    for agent, label, text, preferred, lo, hi, must in [
        ("fraud","available","balance - held >= ",180,80,360,100),
        ("risk","available","balance - held >= ",300,90,390,120),
        ("solvency","lower",GAP+" >= ",480,200,500,240),
        ("liquidity","upper",GAP+" <= ",120,100,600,500)
    ]:
        source = deepcopy(model)
        rule = {"assert":text+str(preferred)}
        if label=="available":
            rule["each"]="Account"
        source["invariants"][label] = rule
        group.append(dict(agent=agent,base_version=1,ontology=source,objectives={
            label:dict(min=lo,max=hi,must=[text+str(must)])}))
    return group


if __name__ == "__main__":
    for plans in (None,PLANS):
        with Database(ontology=model) as db:
            db.seed(rows)
            result=db.resolve_ontology(proposals(),1,preserve=plans)
            proof=result["resolution"]
            print("거래 가능성 보존" if plans else "선호값 우선",
                  {k:v["chosen"] for k,v in proof["settings"].items()})
            print("송금",db.transact("pay","x",1,2,5840)["status"])
            try:
                db.run("edit_Reserve_amount",{"targetId":1,"newValue":10420})
                print("준비금 변경 승인")
            except DBError as e:
                if e.error["code"]!="invariant":
                    raise
                print("준비금 변경 거절")
            print("잔액 합계",db.audit("Account")["current_total"])
