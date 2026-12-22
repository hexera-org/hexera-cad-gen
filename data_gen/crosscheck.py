"""Independent constructive-solid membership vs the reimported STEP, in mm."""

import gmsh
import numpy as np

from . import loft, sketch, sweep
from .inspect import requirements
from .local import depth, margin


def interfaces(shape):
    """Tool face centres, caps and radial samples, with transverse directions."""
    kind, x, y, z, *dims = shape
    if kind in loft.KINDS:
        yield from loft.interfaces(shape)
        return
    if kind == "sweep":
        yield from sweep.interfaces(shape)
        return
    origin = np.array([x, y, z], dtype=float)
    if kind in ("corner_fillet", "corner_chamfer"):
        a, b = np.array(dims[:3]), np.array(dims[3:6])
        length, r = dims[6:]
        for zfrac in (0.2, 0.5, 0.8):
            center = origin + np.cross(a, b) * length * zfrac
            for f in (0.2, 0.5, 0.8):
                if kind == "corner_fillet":
                    radial = np.cos(f * np.pi / 2) * a + np.sin(f * np.pi / 2) * b
                    yield center + r * (a + b - radial), radial
                else:
                    yield center + r * (f * a + (1 - f) * b), (a + b) / np.sqrt(2)
        return
    if kind in sketch.KINDS:
        yield from sketch.interfaces(shape)
        return
    if kind == "sphere":
        for axis in np.eye(3):
            for sign in (-1, 1):
                yield origin + sign * axis * dims[0], axis
        return
    if kind == "torus":
        for axis in np.eye(3)[:2]:
            for sign in (-1, 1):
                center = origin + sign * axis * dims[0]
                for direction in (axis, -axis, np.eye(3)[2], -np.eye(3)[2]):
                    yield center + direction * dims[1], direction
        return
    if kind == "prism":
        radius, height, n, degrees = dims
        vertical = np.eye(3)[2]
        yield origin, vertical
        yield origin + vertical * height, vertical
        for i in range(n):
            a = np.radians(degrees) + (2 * i + 1) * np.pi / n
            direction = np.array([np.cos(a), np.sin(a), 0])
            yield (
                origin + vertical * height / 2 + direction * radius * np.cos(np.pi / n),
                direction,
            )
        return
    if kind in ("box", "rotbox"):
        axes = np.eye(3)
        half = np.array(dims[:3]) / 2
        if kind == "rotbox":
            angle = np.deg2rad(dims[3])
            c, s = np.cos(angle), np.sin(angle)
            axes[:2, :2] = [[c, s], [-s, c]]
            origin[2] += half[2]
        else:
            origin += half
        for direction, size in zip(axes, half, strict=True):
            for sign in (-1, 1):
                yield origin + direction * size * sign, direction
        return
    if kind in ("cylinder", "frustum"):
        axis = np.array(dims[:3], dtype=float)
        r0 = dims[3]
    else:
        axis = np.eye(3)["xyz".index(kind[-1])] * dims[0]
        r0 = dims[-1]
    normal = axis / np.linalg.norm(axis)
    u = np.cross(normal, np.eye(3)[np.argmin(abs(normal))])
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    inner = dims[1] if kind.startswith("ring_") else 0
    for t in (0, 0.5, 1):
        center = origin + t * axis
        radius = (1 - t) * r0 + t * dims[-1]
        for direction in (u, -u, v, -v):
            if t == 0.5:
                yield center + direction * radius, direction
                if inner:
                    yield center + direction * inner, direction
            else:
                yield center + direction * ((inner + radius) / 2), normal


def gauge_conflicts(case, checks):
    """Veto contradictory Boolean extremes, never infer a pass from sampling.

    Classify both sides of tool faces using the complete constructive expression.
    A positive interior margin on *both* predicates witnesses a nonempty open
    intersection. Avoid reliance on the STEP kernel's own coincidence tolerance.
    """
    bounds, probes = requirements(case["spec"], case["values"])
    envelope = ["box", *bounds[:3], *np.subtract(bounds[3:], bounds[:3])]
    # Probe the gauges too: an overlong cutter can put all of its own
    # midpoints and caps outside the stock. Keep work bounded for many holes.
    shapes = [step["shape"] for step in case["steps"]]
    shapes.extend(shape for _, shape, _ in probes.values())
    seeds, directions = map(
        np.array,
        zip(*(pair for shape in shapes for pair in interfaces(shape)), strict=True),
    )
    offsets = np.array([1e-11, 1e-10, 1e-9, 1e-8, 1e-7, 1e-6, 1e-5, 0.001])
    points = (
        seeds[:, None, :]
        + directions[:, None, :] * np.r_[offsets, -offsets][None, :, None]
    ).reshape(-1, 3)
    solid = constructive_margin(points, case["steps"])
    # Floating-point guard only. These probes do not certify smaller clearances.
    scale = max(
        1.0, *(abs(v) for v in bounds), *(abs(v) for s in shapes for v in s[1:])
    )
    guard = 256 * np.finfo(float).eps * scale
    conflicts = {}
    for name, probe in probes.items():
        label = "region:" + name
        result = checks[label]
        if result["status"] == "unverified":
            continue
        violation = solid if probe[0] == "void" else -solid
        if result["status"] == "fail":
            if result["violation_mm3"] != result["fixture_mm3"]:
                continue
            violation = -violation
        margins = np.minimum(violation, depth(points, probe, envelope))
        index = int(margins.argmax())
        if not np.isfinite(margins).all():
            raise ValueError("indeterminate analytical gauge margin")
        if margins[index] > guard:
            conflicts[label] = {
                "status": "unverified",
                "reason": "analytical gauge contradicts Boolean result",
                "point_mm": points[index].tolist(),
                "margin_mm": float(margins[index]),
                "boolean": result,
            }
    return conflicts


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
        if kind in (
            *sketch.KINDS,
            "corner_fillet",
            "corner_chamfer",
            "sweep",
            *loft.KINDS,
        ):
            yield np.array(
                [
                    p + sign * d * 0.0001
                    for p, d in interfaces(step["shape"])
                    for sign in (-1, 1)
                ]
            )
            continue
        if kind in ("sphere", "torus", "prism"):
            # Straddle every supported surface, including the inside of a torus.
            scale = dims[1] if kind == "torus" else dims[0]
            yield np.array(
                [
                    p + sign * d * scale * 0.03
                    for p, d in interfaces(step["shape"])
                    for sign in (-1, 1)
                ]
            )
            continue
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
