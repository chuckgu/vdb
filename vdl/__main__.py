"""python -m vdl MODEL.json [--seed ROWS.json] [--actor KEY]"""

import argparse
import json
import sys
from pathlib import Path

from vdb.engine import decode
from vdb.model import keys, need

from . import DBError, Model, Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--seed", type=Path)
    parser.add_argument("--actor", type=int)
    args = parser.parse_args()
    try:
        model = Model(decode(args.model.read_text()))
        if not args.seed:
            print(json.dumps(model.explain(), indent=2))
            return
        with Store(model, decode(args.seed.read_text())) as db:
            for line in sys.stdin:
                try:
                    req = decode(line)
                    need(type(req) is dict, "Expected object")
                    if "read" in req:
                        keys(req, ["read"])
                        result = db.read(req["read"], actor=args.actor)
                    else:
                        keys(req, ["action", "args"], ["expected_revision"])
                        result = db.run(**req, actor=args.actor)
                    reply = dict(ok=True, value=result)
                except DBError as e:
                    reply = dict(ok=False, error=e.error)
                except ValueError:
                    reply = dict(ok=False, error={"code": "invalid_json"})
                print(json.dumps(reply), flush=True)
    except (DBError, ValueError) as e:
        print(
            json.dumps(e.error if isinstance(e, DBError) else {"code": "invalid_json"}),
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
