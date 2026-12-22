"""Compare two STEP solids in a common frame; never cancel gains against losses."""

import json
import math
import sys
from pathlib import Path

import gmsh

from ..program import primitive
from ..strict import loads


class VolumeImbalance(ValueError):
    """Both Boolean differences were measured but the partition did not close."""


def _mass(parts):
    volumes = []
    for dim, tag in parts:
        if dim != 3:
            raise ValueError("unexpected residual dimension")
        value = gmsh.model.occ.getMass(dim, tag)
        if not math.isfinite(value) or value <= 0:
            raise ValueError("invalid residual")
        volumes.append(value)
    return math.fsum(volumes)


def _protected(parts, windows):
    occ = gmsh.model.occ
    if windows:
        tools = [piece for shape in windows for piece in primitive(shape)]
        parts, _ = occ.cut(occ.copy(parts), tools)
    return parts


def _moments(parts):
    occ = gmsh.model.occ
    volume = _mass(parts)
    centers = [(occ.getMass(*part), occ.getCenterOfMass(*part)) for part in parts]
    return [
        volume,
        *(math.fsum(mass * xyz[i] for mass, xyz in centers) for i in range(3)),
    ]


def _unchanged(before, after, windows):
    # Clip the original bodies separately. A Boolean difference can collapse
    # near-coincident surfaces even though their first moments differ.
    a, b = (_moments(_protected(parts, windows)) for parts in (before, after))
    return all(
        math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-8)
        for x, y in zip(a, b, strict=True)
    )


def _difference(left, right, windows):
    occ = gmsh.model.occ
    parts, _ = occ.cut(occ.copy(left), occ.copy(right))
    amount = _mass(parts)
    result = {"volume_mm3": amount, "pieces": len(parts)}
    if windows and parts:
        parts = _protected(parts, windows)
    if windows:
        result["outside_mm3"] = _mass(parts)
        if result["outside_mm3"] > amount + 1e-7:
            raise ValueError("invalid residual after clipping")
    if parts:
        largest = max(parts, key=lambda part: occ.getMass(*part))
        result["largest_bounds_mm"] = occ.getBoundingBox(*largest)
        result["largest_centroid_mm"] = occ.getCenterOfMass(*largest)
    return result


def compare(work, policy):
    occ = gmsh.model.occ
    before, after = (
        occ.importShapes(str(work / name), format="step")
        for name in ("before.step", "after.step")
    )
    if len(before) != 1 or len(after) != 1 or before == after:
        raise ValueError("expected two single solids")
    return measure(before, after, policy)


def _partition(body, windows):
    """Measure both halves independently, not by subtracting scalar masses."""
    occ = gmsh.model.occ
    exterior = _protected(body, windows)
    tools = [piece for shape in windows for piece in primitive(shape)]
    interior, _ = occ.intersect(occ.copy(body), tools)
    return exterior, {
        "whole": _moments(body),
        "inside": _moments(interior),
        "outside": _moments(exterior),
    }


def _locality(before, after, policy):
    from .edits import locality_status

    windows = policy["windows"]
    a, first = _partition(before, windows)
    b, second = _partition(after, windows)
    if not a or not b:
        raise ValueError("no protected material to compare")
    # On the protected side, retain the original two differences, intersection,
    # mass balance and independent first-moment check. Never infer unchanged
    # material just because the mass happens to match.
    exterior = measure(a, b, {"windows": [], "mode": "either", "minimum_change_mm3": 0})
    result = {
        "proof": "locality",
        "before": first,
        "after": second,
        "exterior": exterior,
        "outside_mm3": exterior["symmetric_difference_mm3"],
    }
    result["status"], result["change_lower_bound_mm3"] = locality_status(result, policy)
    return result


def measure(before, after, policy):
    if policy.get("proof") == "locality":
        return _locality(before, after, policy)
    occ = gmsh.model.occ
    first, second = _mass(before), _mass(after)
    if not first or not second:
        raise ValueError("no solid volume")
    common, _ = occ.intersect(occ.copy(before), occ.copy(after))
    shared = _mass(common)
    added = _difference(after, before, policy["windows"])
    removed = _difference(before, after, policy["windows"])
    for total, residual in ((first, removed), (second, added)):
        if not math.isclose(
            total, shared + residual["volume_mm3"], rel_tol=1e-8, abs_tol=1e-7
        ):
            raise VolumeImbalance(
                "inconsistent volume balance", first, second, shared, added, removed
            )
    outside = added.get("outside_mm3", 0) + removed.get("outside_mm3", 0)
    changed = added["volume_mm3"] + removed["volume_mm3"]
    mode = policy["mode"]
    ok = (
        outside == 0
        and (mode != "add" or removed["volume_mm3"] == 0)
        and (mode != "remove" or added["volume_mm3"] == 0)
        and changed >= policy["minimum_change_mm3"]
    )
    status = "pass" if ok else "fail"
    if (changed == 0 and not _unchanged(before, after, [])) or (
        policy["windows"]
        and outside == 0
        and not _unchanged(before, after, policy["windows"])
    ):
        status = "unverified"
    return {
        "status": status,
        "before_mm3": first,
        "after_mm3": second,
        "added": added,
        "removed": removed,
        "symmetric_difference_mm3": changed,
        "outside_mm3": outside if policy["windows"] else None,
        "common_mm3": shared,
        "iou": shared / (shared + changed),
    }


if __name__ == "__main__":
    root = Path("/work")
    gmsh.initialize([], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        rule = loads((root / "policy.json").read_bytes())
        try:
            report = compare(root, rule)
        except VolumeImbalance as exc:
            if sys.argv[1:] != ["--competition"]:
                raise
            from .overlap import integrate

            _, first, second, shared, added, removed = exc.args
            report = {
                "status": "unverified",
                "imbalance": {
                    "before_mm3": first,
                    "after_mm3": second,
                    "common_mm3": shared,
                    "added": added,
                    "removed": removed,
                },
                "before": integrate(root / "before.step"),
                "after": integrate(root / "after.step"),
            }
        (root / "result.json").write_text(json.dumps(report, allow_nan=False))
    finally:
        gmsh.finalize()
