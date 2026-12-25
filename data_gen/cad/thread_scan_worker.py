"""Metrology of generated STEP thread pairs, separate from the construction worker."""

import math
import re
import sys
from itertools import pairwise
from pathlib import Path

import gmsh
import numpy as np

from ..strict import key, loads
from . import attachment, thread


def knots(raw):
    # Only the bounded OCC writer's non-rational piecewise bicubics. Do not
    # extrapolate a polynomial from samples on a general trimmed NURBS face.
    blocks = raw.split(b"B_SPLINE_SURFACE_WITH_KNOTS(")[1:]
    counts = []
    for block in blocks:
        text = b"".join(block.split(b";", 1)[0].split())
        if not text.startswith(b"'',3,3,(") or not text.endswith(
            b".PIECEWISE_BEZIER_KNOTS.)"
        ):
            raise ValueError("unsupported thread surface")
        _, meta = text.split(b".UNSPECIFIED.,.F.,.F.,.F.,")
        groups = re.findall(rb"\(([^()]+)\)", meta)
        u, v, x, y = ([float(t) for t in group.split(b",")] for group in groups)
        n = len(y) - 1
        if (
            not 48 <= n <= 192
            or x != list(range(5))
            or y != list(range(n + 1))
            or u != [4, 3, 3, 3, 4]
            or v != [4] + [3] * (n - 1) + [4]
        ):
            raise ValueError("unexpected thread knots")
        counts.append(n)
    return sorted(counts)


def rail_lead(rail, *, scalar):
    """Recover winding from the measured axial rail, without rounding the lead."""
    if scalar:
        # Vector atan2 may differ by one ulp with array alignment. For the
        # new deep stacks use scalar atan2 and sum principal increments in
        # a fixed order. The verified rail advances at most 1/48 turn per sample.
        angles = [math.atan2(y, x) for x, y, _ in rail]
        increments = [math.remainder(b - a, math.tau) for a, b in pairwise(angles)]
        if not all(0 < abs(v) < math.pi / 4 for v in increments):
            raise ValueError("unresolved helical rail")
        winding = math.fsum(increments)
    else:
        # Preserve the original pair and cartridge evidence format.
        angles = np.unwrap(np.arctan2(rail[:, 1], rail[:, 0]))
        winding = angles[-1] - angles[0]
    if not math.isfinite(winding) or not winding:
        raise ValueError("invalid helical winding")
    return float(math.tau * (rail[-1, 2] - rail[0, 2]) / winding)


def read_face(face, pair, kind, dz, angle, origin):
    m = gmsh.model
    nut = kind == "nut"
    z0 = pair.projection + dz if nut else 0
    height = pair.nut if nut else pair.thread_end
    n = math.ceil(height / pair.pitch * 16)
    low, high = m.getParametrizationBounds(*face)
    if max(abs(low)) > 1e-8 or math.dist(high, [4, n]) > 1e-8:
        raise ValueError("unexpected thread trim")
    # Identify each quarter by its actual phase, including any rigid pose.
    start = m.getValue(*face, [0, 0]) - origin
    phase = math.atan2(start[1], start[0]) / math.tau - pair.hand * z0 / pair.pitch
    side = round(4 * phase + 0.5) % 4
    u, v = np.meshgrid(np.arange(13) / 3, np.arange(3 * n + 1) / 3)
    uv = np.stack([u, v], axis=-1)
    xyz = m.getValue(*face, uv.ravel()).reshape(*u.shape, 3) - origin

    # Construct an independent analytic Hermite interpolant from endpoint
    # values and angular derivatives, not the generator's control points.
    def polar(t, start, step, r, slope):
        i = np.floor(t)
        w = t - i

        def jet(j):
            e = np.exp(1j * (start + step * j))
            return e * (r + slope * j), e * (slope + 1j * step * (r + slope * j))

        a, da = jet(i)
        b, db = jet(i + 1)
        return (
            a * (1 + 2 * w) * (1 - w) ** 2
            + da * w * (1 - w) ** 2
            + b * w**2 * (3 - 2 * w)
            + db * w**2 * (w - 1)
        )

    radius = pair.major + (pair.relief if nut else 0)
    r = radius if side < 2 else radius - pair.depth
    slope = (0, -1, 0, 1)[side] * pair.depth / 4
    profile = polar(u, math.tau * (side / 4 - 0.125), math.tau / 16, r, slope)
    rotation = polar(
        v,
        pair.hand * math.tau * (z0 - dz) / pair.pitch + angle,
        pair.hand * math.tau * height / (n * pair.pitch),
        1,
        0,
    )
    diff = xyz[:, :, 0] + 1j * xyz[:, :, 1] - profile * rotation
    err = float(np.max(np.hypot(abs(diff), xyz[:, :, 2] - (z0 + v * height / n))))
    # The absolute row sum of the inverse cubic Bernstein sample matrix
    # at 0,1/3,2/3,1 is <6. Tensor inversion amplifies errors by <36.
    if not err * 36 < 1e-7:
        raise ValueError("thread surface deviation")
    normal = m.getNormal(face[1], [2, n / 2])
    mid = m.getValue(*face, [2, n / 2]) - origin
    if not (normal[:2] @ mid[:2]) * (-1 if nut else 1) > 0:
        raise ValueError("inverted flank")
    lead = rail_lead(xyz[:, 0, :], scalar=pair.shank == 2 and pair.nut in (5.2, 5.5))
    return {
        "quarter": side,
        "signed_lead_mm": lead,
        "samples": u.size,
        "max_error_mm": err,
        "spans": n,
    }


def read_body(body, pair, kind, pose, origin=(0, 0, 0)):
    m = gmsh.model
    faces = m.getBoundary([body], combined=False, oriented=False)
    nut = kind == "nut"
    dz = pose["dz_mm"] if nut else 0
    angle = math.radians(pose["angle_deg"]) if nut else 0
    if len(faces) != (12 if nut else 15) or len(m.occ.getSurfaceLoops(body[1])[0]) != 1:
        raise ValueError("unexpected topology")
    rows = [
        read_face(f, pair, kind, dz, angle, origin)
        for f in faces
        if m.getType(*f) == "BSpline surface"
    ]
    if sorted(r["quarter"] for r in rows) != list(range(4)):
        raise ValueError("incomplete thread")
    return sorted(rows, key=lambda r: r["quarter"])


def controls(bodies, pair, origin=(0, 0, 0)):
    # At mid-height, locate material inside both the original crest and
    # the displaced nut root. Query both imported solids in their local frames.
    m = gmsh.model
    z = pair.projection + pair.nut / 2
    r = pair.major - (pair.depth - pair.relief) / 2
    theta = pair.hand * math.tau * z / pair.pitch

    def point(angle, level):
        return [r * math.cos(angle), r * math.sin(angle), level]

    results = {}
    for name, pose in pair.controls().items():
        world = point(theta, z)
        local = point(theta - math.radians(pose["angle_deg"]), z - pose["dz_mm"])
        hits = [
            m.isInside(*body, [x + offset for x, offset in zip(p, origin, strict=True)])
            for body, p in zip(bodies, [world, local], strict=True)
        ]
        results[name] = {
            "pose": pose,
            "point_mm": world,
            "nut_local_mm": local,
            "inside": hits,
        }
    return results


def scan(root, request):
    pair = thread.Pair(**request["dimensions"])
    m = gmsh.model
    gmsh.initialize(["scan"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    results = {}
    for name, digest in request["hashes"].items():
        path = root / (name + ".step")
        raw = path.read_bytes()
        if attachment.digest(raw) != digest:
            raise ValueError("changed thread input")
        gmsh.clear()
        m.occ.importShapes(str(path), format="step")
        m.occ.synchronize()
        bodies = m.getEntities(3)
        # Head and nut are both hexagons; the bolt extends above the nut.
        bodies.sort(key=lambda b: m.getBoundingBox(*b)[5], reverse=True)
        kinds = [name] if name in ("bolt", "nut") else ["bolt", "nut"]
        pose = request["poses"].get(name, pair.pose(0))
        rows = {
            k: read_body(body, pair, k, pose)
            for k, body in zip(kinds, bodies, strict=True)
        }
        if sorted(item["spans"] for group in rows.values() for item in group) != knots(
            raw
        ):
            raise ValueError("unbound spline layout")
        results[name] = rows
        if name == "installed":
            results["controls"] = controls(bodies, pair)
    return {"request_id": key(request), "scans": results}


if __name__ == "__main__":
    root = Path("/work")
    (root / "scan.json").write_bytes(attachment.encode(scan(root, loads(sys.argv[1]))))
