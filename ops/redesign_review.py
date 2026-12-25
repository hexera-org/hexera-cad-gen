"""Rebuild Astra's submitted arm profiles and verify both settings offline."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, edits, parallel_loads, recipes
from data_gen.cad.benchmark import ERRORS
from data_gen.strict import key, loads

from . import drive_loads, scale_review
from . import redesign_pilot as pilot
from .vehicle_checks import require


def width_at(stations, y):
    for (a, u), (b, v) in pairwise(stations):
        if a <= y <= b:
            return u + (y - a) * (v - u) / (b - a)
    raise ValueError("outside profile")


def peak(stations):
    """Exact web-model extrema on each linear segment, excluding the end zones."""
    length = stations[-1][0]
    tangent = math.tan(math.radians(25))
    candidates = []
    for (a, u), (b, v) in pairwise(stations):
        low, high = max(a, 5.5), min(b, length - 5.5)
        if high < low:
            continue
        slope = (v - u) / (b - a)
        intercept = u - slope * a
        points = [low, high]
        # Derivative of tan(25)/w + 6*(length-y)/w², multiplied by w³.
        divisor = slope * (6 - tangent * slope)
        if divisor:
            y = ((tangent * slope + 6) * intercept + 12 * slope * length) / divisor
            if low < y < high:
                points.append(y)
        for y in points:
            w = width_at(stations, y)
            candidates.append(
                (20 / length / 4 * (tangent / w + 6 * (length - y) / w**2), y, w)
            )
    ratio, y, w = max(candidates)
    return {
        "limit_n": pilot.POLICY.plate_limit_mpa / pilot.POLICY.factor / ratio,
        "station_mm": y,
        "width_mm": w,
    }


def material(before, after):
    left = loads(critic._artifact(before, "product.json"))
    right = loads(critic._artifact(after, "product.json"))
    require(
        left["motion"]["contract"] == right["motion"]["contract"]
        and left["members"].keys() == right["members"].keys(),
        "changed topology",
    )
    evidence = {}
    for name, original in left["members"].items():
        current = right["members"][name]
        if name not in ("lever", "horn"):
            require(original == current, "changed protected member")
            continue
        blobs = [critic._artifact(f, name + "/model.step") for f in (before, after)]
        require(
            [attachment.digest(raw) for raw in blobs]
            == [original["step_sha256"], current["step_sha256"]],
            "unbound member",
        )
        report = edits.compare(*blobs, {"mode": "add", "minimum_change_mm3": 0.01})
        require(
            report["status"] == "pass" and report["removed"]["volume_mm3"] == 0,
            "not an add-only revision",
        )
        evidence[name] = report
    return evidence


def evaluate(folder, entry, original, label, stations, previous):
    case = scale_review.evaluate(folder, entry, label == "edit", previous)
    if case["status"] != "pass":
        return case
    stage = "locality"
    try:
        changes = material(original["folder"], folder)
        grids = {}
        continuous = peak(stations)
        failures = []
        for name, inset in [("refined", 6), ("near", 5.5)]:
            stage = "loads_" + name
            row = drive_loads.analyze(
                folder, case, entry["answer"], pilot.POLICY, inset=inset
            )
            parallel_loads.verify(row, pilot.POLICY)
            require(
                math.dist(
                    row["metrics"]["lengths_mm"],
                    original["grids"][name]["metrics"]["lengths_mm"],
                )
                < 1e-5,
                "changed pivot locations",
            )
            for branch in ("lever", "horn"):
                for cut in row["sections"][branch]:
                    width = width_at(stations, cut["station_mm"])
                    require(
                        abs(cut["area_mm2"] - 4 * width) < 1e-5
                        and abs(cut["offset_mm"]) < 1e-5,
                        "different installed web",
                    )
            (target,) = [r for r in row["cases"] if r["force_n"] == pilot.TARGET]
            failures.extend(target["failures"])
            grids[name] = row
        mass = grids["near"]["moving_mass_g"]
        base = original["grids"]["near"]["moving_mass_g"]
        delta = mass - base
        require(
            math.isclose(
                delta,
                sum(c["added"]["volume_mm3"] for c in changes.values())
                * pilot.POLICY.plate_density_g_cm3
                / 1000,
                abs_tol=1e-6,
            ),
            "mass balance",
        )
        if mass > base * pilot.MASS_RATIO:
            failures.append("mass")
        if continuous["limit_n"] < pilot.TARGET:
            failures.append("web_limit")
        return {
            **case,
            "status": "reject" if failures else "pass",
            "failures": sorted(set(failures)),
            "grids": grids,
            "web": continuous,
            "locality": changes,
            "added_g": delta,
            "mass_ratio": mass / base,
            "limit_n": min(
                continuous["limit_n"], *(r["screen_limit_n"] for r in grids.values())
            ),
        }
    except ERRORS as exc:
        return {**case, "status": "unverified", "failures": [stage, type(exc).__name__]}


def rank(rows):
    result = {}
    for i in pilot.PARENTS:
        eligible = []
        for style in range(len(pilot.STYLES)):
            name = f"{i}-{style}"
            pair = [rows[name + "-" + k] for k in ("nominal", "edit")]
            if all(r["status"] == "pass" for r in pair):
                eligible.append(
                    {
                        "attempt": name,
                        "added_g": max(r["added_g"] for r in pair),
                        "limit_n": min(r["limit_n"] for r in pair),
                    }
                )
        result[str(i)] = sorted(
            eligible, key=lambda r: (r["added_g"], -r["limit_n"], r["attempt"])
        )
    return result


def run(campaign, loads_root, output, *, replay=False):
    parents, jobs, calls = pilot.restore(campaign, loads_root, output)
    dest = output / "review"
    if replay:
        recipes.private(dest)
    elif dest.exists() or dest.is_symlink():
        raise ValueError("existing review")
    with TemporaryDirectory(dir=output) as tmp:
        folder = dest if replay else Path(tmp)
        rows = {}
        pending = {}
        with ThreadPoolExecutor(max_workers=3) as pool:
            for call, (i, style, _) in zip(calls, jobs, strict=True):
                parent = parents[i]
                try:
                    require(
                        call["provider_status"] == "completed", "incomplete response"
                    )
                    updated = pilot.apply(parent["recipe"], call["answer"])
                except (ValueError, TypeError):
                    for label in ("nominal", "edit"):
                        rows[f"{i}-{style}-{label}"] = {
                            "status": "invalid",
                            "failures": ["response"],
                        }
                    continue
                entry = {
                    "answer": updated,
                    "case": ["drive", i],
                    "provider_status": "completed",
                }
                for label, original in parent["settings"].items():
                    name = f"{i}-{style}-{label}"
                    previous = (
                        loads(critic._artifact(dest, name + ".json"))
                        if replay
                        else None
                    )
                    pending[name] = pool.submit(
                        evaluate,
                        folder / name,
                        entry,
                        original,
                        label,
                        call["answer"]["stations"],
                        previous,
                    )
        rows.update({name: future.result() for name, future in pending.items()})
        result = {
            "schema": pilot.SCHEMA,
            "calls_id": key(calls),
            "cases": {k: key(v) for k, v in rows.items()},
            "ranking": rank(rows),
            "manufacturing_qualified": False,
        }
        for name, item in {**rows, "summary": result}.items():
            raw = attachment.encode(item)
            if replay:
                require(
                    critic._artifact(dest, name + ".json") == raw,
                    "changed redesign evidence",
                )
            else:
                (folder / (name + ".json")).write_bytes(raw)
        if not replay:
            folder.rename(dest)
    return {
        "review_id": key(result),
        "statuses": {k: v["status"] for k, v in rows.items()},
        "ranking": result["ranking"],
        "replayed": replay,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("campaign", "loads_root", "output"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
