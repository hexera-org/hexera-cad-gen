"""Score settled rounds offline; compare deterministic evidence on replay."""

import argparse
import json
import math
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic

from data_gen import ledger
from data_gen.cad import attachment, critic, product, recipes
from data_gen.cad.benchmark import ERRORS
from data_gen.strict import key, loads

from . import scale_checks
from . import scale_pilot as pilot


def trial(folder, entry, edit, *, replay):
    family, i = entry["case"]
    recipe = entry["answer"]
    if entry["provider_status"] != "completed" or recipe is None:
        return {
            "status": "response",
            "failures": [
                entry["provider_status"]
                if entry["provider_status"] != "completed"
                else "invalid output"
            ],
        }
    _, _, nominal, challenge = pilot.task(family, i)
    changes = challenge if edit else {}
    stage = "schema"
    result = {}
    try:
        scale_checks.validate(recipe, family, nominal, changes)
        stage = "build"
        result = product.run(folder, recipe, overrides=changes, replay=replay)
        del result["replayed"]
        stage = "checks"
        audit = scale_checks.measure(
            folder, family, {**nominal, **changes}, result["product_id"]
        )
    except ERRORS as exc:
        if replay and stage == "build":
            raise ValueError("product replay diverged") from exc
        # Private diagnostics only. Do not forward errors or raw author text.
        label = str(exc)[:128] if isinstance(exc, ValueError) else type(exc).__name__
        return {**result, "status": stage, "failures": [label or type(exc).__name__]}
    failures = sorted(set(audit.get("failures", [])))
    return {
        **result,
        "audit": audit,
        "failures": failures,
        "status": "checks" if failures else "pass",
    }


def evaluate(folder, entry, edit, previous):
    # A previously unbuildable submission has no product directory. Re-test
    # it in scratch space; neither replace evidence nor count it as a replayed STEP.
    if previous is not None and "product_id" not in previous:
        with TemporaryDirectory(dir=folder.parent) as work:
            return trial(Path(work) / "retry_offline", entry, edit, replay=False)
    return trial(folder, entry, edit, replay=previous is not None)


def score_round(root, i, calls, *, replay):
    folder = root / str(i) / "cad"
    before = {}
    if replay:
        recipes.private(folder)
        before = loads(critic._artifact(folder, "review.json"))["cases"]
    else:
        folder.mkdir(mode=0o700)
    jobs = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for entry in calls:
            for setting in ("nominal", "edit"):
                name = entry["case"][0] + "-" + setting
                jobs[name] = pool.submit(
                    evaluate,
                    folder / name,
                    entry,
                    setting == "edit",
                    before[name] if replay else None,
                )
    cases = {k: v.result() for k, v in jobs.items()}
    report = {
        "plan_id": key(pilot.plan()),
        "calls_id": key(calls),
        "cases": cases,
        "manufacturing_qualified": False,
    }
    raw = attachment.encode(report)
    if replay:
        if raw != critic._artifact(folder, "review.json"):
            raise ValueError("screen evidence differs on replay")
    else:
        (folder / "review.json").write_bytes(raw)
    return report


def stats(rows):
    entries = [entry for entry, _, _ in rows]
    elapsed = sorted(e["elapsed_ms"] for e in entries)
    pairs = Counter((a["status"], b["status"]) for _, a, b in rows)
    both = pairs["pass", "pass"]
    cost = ledger.totals(entries)
    return {
        **cost,
        "nominal": sum(n for (a, _), n in pairs.items() if a == "pass"),
        "edit": sum(n for (_, b), n in pairs.items() if b == "pass"),
        "both": both,
        "nominal_built": sum("product_id" in a for _, a, _ in rows),
        "products": sum("product_id" in r for _, a, b in rows for r in (a, b)),
        "histories": sum(r.get("members", 0) for _, a, b in rows for r in (a, b)),
        "distinct_recipes": len(
            {key(c["answer"]) for c in entries if isinstance(c["answer"], dict)}
        ),
        "micro_usd_per_pass": round(cost["micro_usd"] / both) if both else None,
        "median_ms": median(elapsed),
        "p95_ms": elapsed[math.ceil(0.95 * len(entries)) - 1],
        "stage_pairs": {a + "/" + b: n for (a, b), n in pairs.items()},
        "failure_cases": dict(
            Counter(
                issue
                for _, a, b in rows
                for issue in sorted(
                    {v["status"] + ": " + f for v in (a, b) for f in v["failures"]}
                )
            )
        ),
    }


def run(root, *, round_index=None, replay=False):
    if round_index is not None and round_index not in range(pilot.ROUNDS):
        raise ValueError("invalid round")
    seen = set()
    rows = []
    ids = []
    for i in range(pilot.ROUNDS if round_index is None else round_index + 1):
        calls = pilot.restore(root, i, seen)
        if round_index is not None and i != round_index:
            continue
        start = monotonic()
        report = score_round(root, i, calls, replay=replay)
        ids.append(key(report))
        cases = report["cases"]
        for call in calls:
            family = call["case"][0]
            rows.append((call, cases[family + "-nominal"], cases[family + "-edit"]))
        print(
            json.dumps(
                {
                    "round": i,
                    "seconds": round(monotonic() - start, 2),
                    "statuses": {k: r["status"] for k, r in cases.items()},
                }
            ),
            flush=True,
        )
    summary = {
        "review_ids": ids,
        "manufacturing_qualified": False,
        "total": stats(rows),
        "families": {
            f: stats([r for r in rows if r[0]["case"][0] == f]) for f in pilot.FAMILIES
        },
    }
    if round_index is None:
        if replay and (root / "summary.json").exists():
            if key(summary) != key(loads(critic._artifact(root, "summary.json"))):
                raise ValueError("changed scale summary")
        else:
            ledger.durable(root / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--round-index", type=int)
    parser.add_argument("--replay", action="store_true")
    result = run(**vars(parser.parse_args()))
    print(
        json.dumps({k: v for k, v in result["total"].items() if k != "failure_cases"})
    )
