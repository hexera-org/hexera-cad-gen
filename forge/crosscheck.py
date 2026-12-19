"""Independent constructive-solid membership vs the reimported STEP, in mm."""

import gmsh
import numpy as np

from .local import margin


def constructive_margin(points, steps):
    """The sign represents membership. Magnitude is not exact distance after CSG."""
    result = np.full(len(points), -np.inf)
    for step in steps:
        d = margin(points, step["shape"])
        if step["op"] == "add":
            result = np.maximum(result, d)
        elif step["op"] == "cut":
            result = np.minimum(result, -d)
        else:
            raise ValueError("unknown operation")
    return result


def probe_points(bounds, steps, seed):
    """Mix envelope samples with samples near each tool so tiny cuts are visible."""
    rng = np.random.default_rng(seed)
    lo, hi = np.asarray(bounds).reshape(2, 3)
    yield rng.uniform(lo, hi, (96, 3))
    for step in steps:
        kind, x, y, z, *dims = step["shape"]
        origin = np.array([x, y, z], dtype=float)
        if kind in ("box", "rotbox"):
            p = rng.uniform(-0.05, 1.05, (16, 3)) * dims[:3]
            if kind == "rotbox":
                p[:, :2] -= np.array(dims[:2]) / 2
                c, s = np.cos(np.radians(dims[3])), np.sin(np.radians(dims[3]))
                p[:, :2] = p[:, :2] @ np.array([[c, s], [-s, c]])
            yield origin + p
            continue
        if kind in ("frustum", "cylinder"):
            axis = np.asarray(dims[:3], dtype=float)
            r0 = dims[3]
        else:
            axis = np.eye(3)["xyz".index(kind[-1])] * dims[0]
            r0 = dims[-1]
        unit = axis / np.linalg.norm(axis)
        u = np.cross(unit, np.eye(3)[np.argmin(abs(unit))])
        u /= np.linalg.norm(u)
        v = np.cross(unit, u)
        t = rng.random((16, 1))
        angle = rng.random((16, 1)) * 2 * np.pi
        radius = r0 + (dims[-1] - r0) * t
        if kind.startswith("ring_"):
            radius[::2] = dims[1]
        yield (
            origin
            + t * axis
            + radius
            * rng.uniform(0.85, 1.15, (16, 1))
            * (np.cos(angle) * u + np.sin(angle) * v)
        )


def compare(bounds, steps, seed=0):
    """Call after importing STEP, before adding temporary verification tools."""
    solids = gmsh.model.getEntities(3)
    if len(solids) != 1:
        return {"status": "unverified", "reason": "requires a single solid"}
    points = np.vstack(list(probe_points(bounds, steps, seed)))
    values = constructive_margin(points, steps)
    keep = np.abs(values) > 1e-5
    points = points[keep]
    expected = values[keep] > 0
    observed = np.array([gmsh.model.isInside(*solids[0], p) for p in points])
    if not np.isin(observed, [0, 1]).all():
        raise ValueError("invalid STEP point classification")
    mismatch = np.flatnonzero(expected != observed)
    status = "disagreement" if len(mismatch) else "consistent"
    if len(np.unique(expected)) != 2 and not len(mismatch):
        status = "unverified"
    return {
        "status": status,
        "seed": seed,
        "checked": len(points),
        "ignored": int((~keep).sum()),
        "expected_inside": int(expected.sum()),
        "disagreements": len(mismatch),
        "examples": [
            {"point_mm": points[i].tolist(), "expected_inside": bool(expected[i])}
            for i in mismatch[:5]
        ],
    }


def validate_comparison(record, case, facts):
    if facts["solids"] != 1:
        if record != {"status": "unverified", "reason": "requires a single solid"}:
            raise ValueError("bad multi-body crosscheck")
        return
    if record["seed"] != 0:
        raise ValueError("unexpected verification seed")
    points = np.vstack(list(probe_points(facts["bounds"], case["steps"], 0)))
    margin_mm = constructive_margin(points, case["steps"])
    keep = np.abs(margin_mm) > 1e-5
    checked = int(keep.sum())
    inside = int((margin_mm[keep] > 0).sum())
    errors = record["disagreements"]
    if (
        type(errors) is not int
        or not 0 <= errors <= checked
        or len(record["examples"]) != min(5, errors)
        or record["checked"] != checked
        or record["ignored"] != len(points) - checked
        or record["expected_inside"] != inside
    ):
        raise ValueError("invalid verification counts")
    status = (
        "disagreement"
        if errors
        else ("consistent" if 0 < inside < checked else "unverified")
    )
    if status != record["status"]:
        raise ValueError("inconsistent verification status")
    possible = {
        tuple(point): bool(value > 0)
        for point, value in zip(points[keep], margin_mm[keep], strict=True)
    }
    for example in record["examples"]:
        point = tuple(example["point_mm"])
        if point not in possible or example["expected_inside"] is not possible.pop(
            point
        ):
            raise ValueError("invalid disagreement witness")
