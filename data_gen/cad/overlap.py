"""Competition-only separation bounds from uncut, independently integrated STEP bodies."""

import math

import gmsh
import numpy as np

from ..inspect import import_step
from ..loft import _quadrature
from .attachment import digest


def _plane(face, origin, t, w):
    """Integrate each wire as a signed area vector, independent of OCC mass."""
    model = gmsh.model
    normal = model.getNormal(face[1], [0, 0])
    areas = []
    anchor = model.getValue(*face, [0, 0]) - origin
    for loop in model.occ.getCurveLoops(face[1])[1]:
        spans = []
        for tag in loop:
            edge = (1, int(tag))
            lo, hi = model.getParametrizationBounds(*edge)
            u = lo + (hi - lo) * t
            a, b = model.getValue(*edge, [lo[0], hi[0]]).reshape(2, 3)
            xyz = model.getValue(*edge, u).reshape(-1, 3) - origin
            tangent = model.getDerivative(*edge, u).reshape(-1, 3)
            # Signed fan dA = n . ((p - anchor) x dp) / 2. Each wedge
            # contributes first moments at its triangle centroid, even for
            # a nonconvex wire or an anchor outside the trim.
            da = (hi[0] - lo[0]) * w * (np.cross(xyz - anchor, tangent) @ normal) / 2
            moments = np.r_[da.sum(), da @ ((anchor + 2 * xyz) / 3)]
            spans.append((a, b, moments))
        # Edge parameter directions are not necessarily loop directions.
        start, end, total = spans.pop()
        while spans:
            matches = [
                (j, side)
                for j, span in enumerate(spans)
                for side in (0, 1)
                if math.dist(end, span[side]) <= 1e-7
            ]
            if len(matches) != 1:
                raise ValueError("ambiguous planar trim")
            j, side = matches[0]
            a, b, vector = spans.pop(j)
            end = a if side else b
            total += -vector if side else vector
        if math.dist(end, start) > 1e-7:
            raise ValueError("open planar trim")
        areas.append(total if total[0] > 0 else -total)
    areas.sort(key=lambda item: item[0], reverse=True)
    moments = areas[0] - np.sum(areas[1:], axis=0)
    area = moments[0]
    if area <= 0 or not math.isclose(
        area, model.occ.getMass(*face), rel_tol=1e-8, abs_tol=1e-9
    ):
        raise ValueError("planar area mismatch")
    return normal * area, moments[1:] * normal


def _rectangle(face, lo, hi):
    model = gmsh.model
    loops = model.occ.getCurveLoops(face[1])[1]
    if len(loops) != 1 or len(loops[0]) != 4 or not np.all(hi > lo):
        raise ValueError("unsupported spline trim")
    sides = set()
    for tag in loops[0]:
        edge = (1, int(tag))
        a, b = model.getParametrizationBounds(*edge)
        u = np.linspace(a[0], b[0], 17)
        uv = model.reparametrizeOnSurface(*edge, u, face[1])
        if not np.allclose(
            model.getValue(*face, uv), model.getValue(*edge, u), atol=1e-7, rtol=0
        ):
            raise ValueError("inconsistent trim mapping")
        coords = (uv.reshape(-1, 2) - lo) / (hi - lo)
        for i in (0, 1):
            for side in (0, 1):
                other = coords[:, 1 - i]
                if (
                    np.all(abs(coords[:, i] - side) < 1e-9)
                    and np.allclose(sorted(other[[0, -1]]), [0, 1], atol=1e-9, rtol=0)
                    and (np.all(np.diff(other) > 0) or np.all(np.diff(other) < 0))
                ):
                    sides.add((i, side))
    if len(sides) != 4:
        raise ValueError("not a full rectangular patch")


def _panel(face, origin, t, w):
    model = gmsh.model
    lo, hi = model.getParametrizationBounds(*face)
    _rectangle(face, lo, hi)
    uv = (lo + (hi - lo) * np.stack(np.meshgrid(t, t), axis=-1)).ravel()
    xyz = model.getValue(*face, uv).reshape(-1, 3) - origin
    d = model.getDerivative(*face, uv).reshape(-1, 2, 3)
    jac = np.linalg.norm(np.cross(d[:, 0], d[:, 1]), axis=1)
    weights = np.prod(hi - lo) * np.outer(w, w).ravel() * jac
    if not np.all(jac > 0) or not math.isclose(
        float(weights.sum()), model.occ.getMass(*face), rel_tol=1e-7, abs_tol=1e-8
    ):
        raise ValueError("inconsistent spline area")
    vectors = model.getNormal(face[1], uv).reshape(-1, 3) * weights[:, None]
    return vectors.sum(axis=0), (xyz * vectors).sum(axis=0)


def integrate(path):
    facts = import_step(path)
    if (
        facts["solids"] != 1
        or facts["shells"] != 1
        or facts["edge_incidence_errors"]
        or facts["loose_entities"]
        or not 4 <= facts["faces"] <= 128
    ):
        raise ValueError("unsupported comparison solid")
    origin = np.array(facts["center_mm"])
    faces = gmsh.model.getEntities(2)
    methods = {"Plane": _plane, "BSpline surface": _panel}
    estimates = []
    for order in (12, 24, 48):
        t, w = _quadrature(order)
        rows = [methods[gmsh.model.getType(*f)](f, origin, t, w) for f in faces]
        closure, flux = np.sum(rows, axis=0)
        if not np.linalg.norm(closure) < 1e-8 * facts["area_mm2"]:
            raise ValueError("inconsistent integrated boundary")
        estimates.append(flux.tolist())
    return {
        "step_sha256": digest(path.read_bytes()),
        "raw_mm3": facts["volume_mm3"],
        "axis_volumes_mm3": estimates,
    }


def _interval(record, expected, data):
    raw = record["raw_mm3"]
    rows = record["axis_volumes_mm3"]
    if (
        record["step_sha256"] != digest(data)
        or type(raw) not in (int, float)
        or not 0 < raw < math.inf
        or not math.isclose(raw, expected, rel_tol=1e-7, abs_tol=1e-6)
        or len(rows) != 3
        or any(len(row) != 3 for row in rows)
    ):
        raise ValueError("unbound volume measurements")
    estimates = [v for row in rows for v in row]
    if not all(
        type(v) in (int, float) and math.isclose(v, raw, rel_tol=1e-8, abs_tol=1e-7)
        for v in estimates
    ):
        raise ValueError("inconsistent axis integrals")
    if any(
        not math.isclose(x, y, rel_tol=1e-10, abs_tol=1e-9)
        for x, y in zip(rows[-2], rows[-1], strict=True)
    ):
        raise ValueError("unconverged volume")
    # Include all measurements and expand by more than the comparison and
    # release tolerances. This is a numerical guard, not interval arithmetic.
    guard = max(1e-5, raw * 1e-6)
    return min(raw, expected, *estimates) - guard, max(
        raw, expected, *estimates
    ) + guard


def separation(report, before, after, a, b):
    """Never claim an exact overlap, identity, or preservation of a protected edit."""
    raw = report["imbalance"]
    common = raw["common_mm3"]
    if (
        report["status"] != "unverified"
        or type(common) not in (int, float)
        or not 0 <= common < math.inf
    ):
        raise ValueError("invalid intersection evidence")
    balanced = True
    for side, field in (("before", "removed"), ("after", "added")):
        residual = raw[field]["volume_mm3"]
        total = raw[side + "_mm3"]
        if (
            type(residual) not in (int, float)
            or not 0 <= residual < math.inf
            or type(total) not in (int, float)
            or not math.isclose(
                total, report[side]["raw_mm3"], rel_tol=1e-8, abs_tol=1e-7
            )
        ):
            raise ValueError("invalid partition evidence")
        balanced &= math.isclose(total, common + residual, rel_tol=1e-8, abs_tol=1e-7)
    if balanced:
        raise ValueError("expected an inconsistent partition")
    left = _interval(report["before"], a["volume_mm3"], before)
    right = _interval(report["after"], b["volume_mm3"], after)
    small, large = sorted((left, right))
    # Intersection <= smaller volume and union >= larger volume.
    gap = large[0] - small[1]
    if small[0] <= 0 or gap <= 1e-6 or small[1] >= 0.99 * large[0]:
        raise ValueError("volume bounds do not resolve similarity")
    return {
        "method": "volume_bounds",
        "iou_upper_bound": small[1] / large[0],
        "symmetric_difference_lower_bound_mm3": gap,
        "measurements": report,
    }
