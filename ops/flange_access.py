"""Compare measured service corridors before and after cross-drive flange edits."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, fit, recipes, thread
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import coupling_pilot, thread_study
from .vehicle_checks import require

REVIEW = "73b2f29b27f5beff1e3636307e276b1b061d55be426b42d1edaa2bfb39fa97ad"
MARGIN = "be818f20d42b45d644310ab80196c3d818a537594b2122ac80201d23e129fd8e"
RADIUS = 5.35 + 0.20


def centers(pcd, count, phase):
    return [
        [
            pcd / 2 * f(math.radians(phase) + math.tau * i / count)
            for f in (math.cos, math.sin)
        ]
        for i in range(count)
    ]


def verify(request, evidence):
    require(key(request) == evidence["request_id"], "unbound tool measurements")
    blocked = []
    boxes = {}
    if request.get("bound_threads"):
        boxes = evidence["thread_boxes"]
        expected = {
            f"{part}_{i}"
            for part in ("bolt", "nut")
            for i in range(len(request["centers"]))
        }
        require(
            set(boxes) == expected and expected <= set(request["signatures"]),
            "missing threaded neighbor",
        )
    for i, (xy, station) in enumerate(
        zip(request["centers"], evidence["stations"], strict=True)
    ):
        require(set(station) == {"upper", "lower"}, "missing approach")
        expected = set(request["signatures"]) - {f"bolt_{i}", f"nut_{i}"}
        for name in expected.intersection(boxes):
            box = boxes[name]
            require(
                len(box) == 6
                and all(math.isfinite(x) for x in box)
                and all(box[j] < box[j + 3] for j in range(3)),
                "invalid STEP bounds",
            )
            # The entire infinite cylinder must miss the STEP bounding box.
            distance = math.hypot(
                *(max(box[j] - v, 0, v - box[j + 3]) for j, v in enumerate(xy))
            )
            require(
                distance > request["radius"] + 1e-6,
                "threaded socket clearance unresolved",
            )
        expected -= set(boxes)
        for side, rows in station.items():
            require(set(rows) == expected, "missing obstruction check")
            for name, row in rows.items():
                status = fit.verdict(row, 0)
                require(
                    status in ("clear", "interference", "contact_or_unresolved"),
                    "unknown socket clearance",
                )
                if status != "clear":
                    blocked.append(
                        {
                            "index": i,
                            "side": side,
                            "part": name,
                            "center_mm": xy,
                            "overlap_mm3": row["overlap_mm3"],
                        }
                    )
    return blocked


def inspect(folder, report, points, thick, plate=6, *, washer=0.8):
    raw = critic._artifact(folder, "assembly.step", 32 * 1024**2)
    require(
        attachment.digest(raw) == report["assembly"]["assembly_sha256"],
        "changed installed assembly",
    )
    request = {
        "sha256": attachment.digest(raw),
        "signatures": thread_study.signatures(report),
        "centers": points,
        "upper": thick + washer + 0.02,
        "lower": -plate - washer - 0.02,
        "radius": RADIUS,
    }
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        evidence = thread._worker(work, "cad.socket_worker", request, "access.json")
    blocked = verify(request, evidence)
    return {
        "request": request,
        "measurements": evidence,
        "blocked": blocked,
        "clear_without_pin_and_wire": all(
            v["part"] in ("pin", "keeper") for v in blocked
        ),
    }


def parents(campaign, margin):
    calls = coupling_pilot.restore(campaign)
    root = campaign / "review"
    recipes.private(root)
    recipes.private(margin)
    summary = loads(critic._artifact(root, "summary.json"))
    checks = loads(critic._artifact(margin, "margin.json"))
    require(
        key(summary) == REVIEW
        and key(checks) == MARGIN
        and checks["review_id"] == REVIEW
        and summary["calls_id"] == key(calls),
        "changed parent campaign",
    )
    return calls, summary, checks


def run(campaign, margin, output, *, replay=False):
    require(
        not any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, campaign, margin)
        ),
        "separate output",
    )
    calls, summary, checks = parents(campaign, margin)
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new output required")
    jobs = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, entry in enumerate(calls):
            dims = entry["answer"]
            pcd = coupling_pilot.LOADS[i % 4][3]
            for label in ("nominal", "short"):
                name = f"{i:02}-{label}"
                root = campaign / "review"
                case = loads(critic._artifact(root, name + ".json"))
                report = loads(critic._artifact(root / name, "product.json"))
                require(
                    key(case) == summary["cases"][name]
                    and key(report)
                    == case["product_id"]
                    == checks["cases"][name]["product_id"],
                    "changed source",
                )
                jobs[name] = pool.submit(
                    inspect,
                    root / name,
                    report,
                    centers(pcd, dims["holes"], 0),
                    dims["thick"],
                )
    rows = {k: j.result() for k, j in jobs.items()}
    result = {
        "review": REVIEW,
        "margin": MARGIN,
        "cases": {n: key(r) for n, r in rows.items()},
        "manufacturing_qualified": False,
    }
    with TemporaryDirectory(dir=output.parent) as tmp:
        for name, row in {**rows, "summary": result}.items():
            raw = attachment.encode(row)
            if replay:
                require(
                    critic._artifact(output, name + ".json") == raw,
                    "changed tool evidence",
                )
            else:
                (Path(tmp) / (name + ".json")).write_bytes(raw)
        if not replay:
            Path(tmp).rename(output)
    return {
        "access_id": key(result),
        "blocked_settings": sum(bool(r["blocked"]) for r in rows.values()),
        "clear_without_pin_and_wire": sum(
            r["clear_without_pin_and_wire"] for r in rows.values()
        ),
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("campaign", "margin", "output"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
