"""Run python -m examples.domains."""

from pathlib import Path

from vdb.engine import decode
from vdl import Model, Store

ROOT = Path(__file__).resolve().parents[3] / "examples/domains"
DOMAINS = ("reservation", "hr", "health", "logistics", "saas")


def load(domain):
    return tuple(
        decode((ROOT / (domain + suffix + ".json")).read_text()) for suffix in ("", ".seed")
    )


if __name__ == "__main__":
    for domain in DOMAINS:
        spec, seed = load(domain)
        model = Model(spec)
        print(domain)
        for action, report in model.explain().items():
            print(
                " ",
                action,
                *(f"{c['rule']}={c['stage']}" for c in report["checks"] if c["kind"] != "range"),
            )
        with Store(model, seed) as db:
            print(db.audit())
