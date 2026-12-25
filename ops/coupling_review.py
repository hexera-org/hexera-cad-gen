"""Rebuild both installed configurations for every settled cross-drive brief."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, coupling, coupling_check, critic, product, recipes
from data_gen.cad.benchmark import ERRORS
from data_gen.strict import key, loads

from . import coupling_pilot as pilot
from .vehicle_checks import require


def evaluate(folder, answer, load, change, previous):
    stage = "dimensions"
    result = {}
    try:
        recipe = coupling.recipe(answer, load[0], load[3])
        stage = "build"
        result = product.run(
            folder,
            recipe,
            overrides={"height": answer["height"] + change} if change else {},
            replay=previous is not None,
        )
        del result["replayed"]
        stage = "audit"
        audit = coupling_check.audit(
            folder, result["product_id"], answer, load, change, pilot.plan()["controls"]
        )
        return {**result, **audit, "status": "reject" if audit["failures"] else "pass"}
    except ERRORS as exc:
        if previous is not None and stage == "build":
            raise ValueError("changed coupling product") from exc
        return {
            **result,
            "status": stage,
            "failures": [
                str(exc)[:100] if isinstance(exc, ValueError) else type(exc).__name__
            ],
        }


def run(output, *, replay=False):
    calls = pilot.restore(output)
    root = output / "review"
    if replay:
        recipes.private(root)
    elif root.exists() or root.is_symlink():
        raise ValueError("existing review")
    rows = {}
    with TemporaryDirectory(dir=output) as tmp:
        pending = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for i, entry in enumerate(calls):
                for label, change in [("nominal", 0), ("short", -2)]:
                    name = f"{i:02}-{label}"
                    if (
                        entry["provider_status"] != "completed"
                        or entry["answer"] is None
                    ):
                        rows[name] = {
                            "status": "response",
                            "failures": ["incomplete or unusable"],
                        }
                        continue
                    previous = (
                        loads(critic._artifact(root, name + ".json"))
                        if replay
                        else None
                    )
                    if previous is not None and "product_id" not in previous:
                        previous = None
                    folder = (root if previous is not None else Path(tmp)) / name
                    pending[name] = pool.submit(
                        evaluate,
                        folder,
                        entry["answer"],
                        pilot.LOADS[i % 4],
                        change,
                        previous,
                    )
        rows.update({k: f.result() for k, f in pending.items()})
        passed = [
            i
            for i in range(16)
            if all(
                rows[f"{i:02}-{label}"]["status"] == "pass"
                for label in ("nominal", "short")
            )
        ]
        summary = {
            "schema": pilot.SCHEMA,
            "calls_id": key(calls),
            "plan_id": key(pilot.plan()),
            "paired": passed,
            "cases": {k: key(r) for k, r in rows.items()},
            "manufacturing_qualified": False,
        }
        for name, row in {**rows, "summary": summary}.items():
            raw = attachment.encode(row)
            if replay:
                require(
                    critic._artifact(root, name + ".json") == raw,
                    "changed coupling review",
                )
            else:
                (Path(tmp) / (name + ".json")).write_bytes(raw)
        if not replay:
            Path(tmp).rename(root)
    return {
        "review_id": key(summary),
        "paired": passed,
        "built": sum("product_id" in r for r in rows.values()),
        "audited": sum("audit" in r for r in rows.values()),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
