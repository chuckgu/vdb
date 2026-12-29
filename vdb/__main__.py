"""One JSON request per line. Only documented operations are dispatched."""
import argparse
import inspect
import json
import sys
from pathlib import Path

from .engine import Database, DBError, decode, need


def main():
    parser = argparse.ArgumentParser(description="VDB JSONL session")
    model = parser.add_mutually_exclusive_group()
    model.add_argument("--schema", type=Path, help="Create a new database with this schema")
    model.add_argument("--ontology", type=Path, help="Compile an ontology instead of supplying a schema")
    parser.add_argument("--file", type=Path, help="Persist data in this file (default in-memory)")
    opts = parser.parse_args()
    schema = decode(opts.schema.read_text()) if opts.schema else None
    ontology = decode(opts.ontology.read_text()) if opts.ontology else None
    with Database(schema, opts.file, ontology=ontology) as db:
        ops = {key: getattr(db, key) for key in
               ("ingest", "prepare", "run", "explain", "describe", "records",
                "prepare_transaction", "explain_pair", "enable_commits", "transact_many",
                "transact", "audit", "history", "certify", "explain_fact",
                "certify_total", "check_total", "derive", "proof_graph", "proof_values",
                "ontology_plan", "seed", "plan_ontology", "evolve", "ontology_history",
                "plan_merge", "merge_ontology", "plan_resolution", "resolve_ontology",
                "plan_schedule", "install_schedule", "schedule_status", "settle_schedule",
                "observe_schedule", "add_obligations", "prepare_action", "run_action","audit_workflow",
                "plan_intent","prepare_intent","resolve_request","prepare_request",
                "record_request","forget_request","update_context")}
        for line in sys.stdin:
            try:
                request = decode(line)
                need(type(request) is dict, "Object required")
                op = request.pop("op", None)
                need(type(op) is str and op in ops, "Unknown operation")
                fn = ops[op]
                try:
                    inspect.signature(fn).bind(**request)
                except TypeError as e:
                    raise DBError("request", str(e)) from None
                reply = {"ok": True, "value": fn(**request)}
            except DBError as e:
                reply = {"ok": False, "error": e.error}
            except (ValueError, RecursionError):
                reply = {"ok": False, "error": {"code": "invalid_json"}}
            print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
