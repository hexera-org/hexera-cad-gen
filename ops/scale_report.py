"""Aggregate completed scale rounds, keeping post-hoc probes out of the score."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen import ledger
from data_gen.cad import critic, recipes
from data_gen.cad.benchmark import ERRORS
from data_gen.strict import key, loads

from . import scale_checks, scale_pilot, scale_review, vehicle_checks


def diagnostic(folder, family, dims, case):
    """Only investigate two known sources of over-rejection; never update CAD."""
    if case["status"] != "checks" or (family, case["failures"]) not in (
        ("rotor", ["rotor member"]),
        ("housing", ["bore count"]),
    ):
        return None
    report = loads(critic._artifact(folder, "product.json"))
    if key(report) != case["product_id"] or report.get("frames") or "motion" in report:
        raise ValueError("changed static product")
    try:
        if family == "rotor":
            vehicle_checks.require(len(report["members"]) == 1, "rotor count")
            audit = vehicle_checks.rotor(folder, dims["vanes"])
            vehicle_checks.require(
                max(row[0] for row in audit["tracks_mm"]) <= 103.5 + scale_checks.EPS,
                "pad margin",
            )
        else:
            audit = scale_checks.housing(
                folder, report, **dims, distinguish_reliefs=True
            )
    except ERRORS as exc:
        return {
            "status": "unverified",
            "issue": str(exc)[:128]
            if isinstance(exc, ValueError)
            else type(exc).__name__,
        }
    return {"status": "geometry_only", "audit": audit}


def collect(root, rounds):
    if type(rounds) is not int or not 1 <= rounds <= scale_pilot.ROUNDS:
        raise ValueError("invalid round count")
    frozen = scale_pilot.plan()
    seen = set()
    ids = []
    rows = []
    jobs = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i in range(rounds):
            calls = scale_pilot.restore(root, i, seen)
            folder = root / str(i) / "cad"
            recipes.private(folder)
            report = loads(critic._artifact(folder, "review.json"))
            if report["plan_id"] != key(frozen) or report["calls_id"] != key(calls):
                raise ValueError("unbound review")
            ids.append(key(report))
            for entry in calls:
                family = entry["case"][0]
                _, _, nominal, changes = scale_pilot.task(family, i)
                pair = []
                for label, dims in [
                    ("nominal", nominal),
                    ("edit", {**nominal, **changes}),
                ]:
                    name = family + "-" + label
                    case = report["cases"][name]
                    pair.append(case)
                    jobs[f"{i}/{name}"] = pool.submit(
                        diagnostic, folder / name, family, dims, case
                    )
                rows.append((entry, *pair))
    probes = {k: job.result() for k, job in jobs.items() if job.result() is not None}
    summary = {
        "review_ids": ids,
        "manufacturing_qualified": False,
        "total": scale_review.stats(rows),
        "families": {
            f: scale_review.stats([r for r in rows if r[0]["case"][0] == f])
            for f in scale_pilot.FAMILIES
        },
    }
    return summary, probes


def run(root, rounds):
    summary, probes = collect(root, rounds)
    if rounds == scale_pilot.ROUNDS:
        for name, data in [
            ("summary.json", summary),
            (
                "diagnostic.json",
                {"review_ids": summary["review_ids"], "unranked": probes},
            ),
        ]:
            if (root / name).exists():
                if key(data) != key(loads(critic._artifact(root, name))):
                    raise ValueError("changed scale report")
            else:
                ledger.durable(root / name, data)
    return {
        "rounds": rounds,
        "complete": rounds == scale_pilot.ROUNDS,
        "summary_id": key(summary),
        "score": {
            f: {k: r[k] for k in ("calls", "nominal_built", "nominal", "edit", "both")}
            for f, r in {"total": summary["total"], **summary["families"]}.items()
        },
        "diagnostic_only": {k: v["status"] for k, v in probes.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--rounds", type=int, default=scale_pilot.ROUNDS)
    print(json.dumps(run(**vars(parser.parse_args()))))
