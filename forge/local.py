"""Local geometry witnesses on the reloaded linear mesh, independent of OCC."""

import math
from itertools import combinations

import numpy as np

from .inspect import requirements

EPS_MM = 1e-7  # numerical contact band, not a manufacturing tolerance
METHOD = "linear-fixture-witness-v3"


def bore_axis(probe):
    want, shape, holes = probe
    if want == "void" and not holes and shape[0] == "cylinder":
        return 2  # rotate into a local axial frame before clipping
    if want != "void" or holes or shape[0] not in ("x", "y", "z"):
        return None
    return "xyz".index(shape[0])


def clipped_groups(vertices, axis, lower, upper):
    """Vertices of convex tet/slab intersections grouped by clipping pattern.

    Only original vertices and edge/cap intersections can be extrema. Exclude
    cap-only touches. Indices refer to the original, not the clipped array.
    """
    if lower >= upper:
        return
    z = vertices[:, :, axis]
    active = (z.max(1) > lower) & (z.min(1) < upper)
    inside = (z >= lower) & (z <= upper)
    full = active & inside.all(1)
    if full.any():
        yield np.flatnonzero(full), vertices[full]
    indices = np.flatnonzero(active & ~full)
    if not len(indices):
        return
    codes = np.where(z[indices] < lower, -1, np.where(z[indices] > upper, 1, 0))
    patterns, labels = np.unique(codes, axis=0, return_inverse=True)
    for n, pattern in enumerate(patterns):
        ids = indices[labels.ravel() == n]
        v = vertices[ids]
        corners = [v[:, i] for i in np.flatnonzero(pattern == 0)]
        for i, j in combinations(range(vertices.shape[1]), 2):
            for sign, cap in ((-1, lower), (1, upper)):
                if (pattern[i] == sign) != (pattern[j] == sign):
                    edge = v[:, j] - v[:, i]
                    t = (cap - v[:, i, axis]) / edge[:, axis]
                    corners.append(v[:, i] + t[:, None] * edge)
        yield ids, np.stack(corners, axis=1)


def closest_to_axis(vertices, axis, origin):
    """Minimize radius over entire linear tetrahedra, not just vertices.

    Projecting each tetrahedron into the plane normal to the bore gives a
    convex polygon. Its nearest point is on a projected edge unless the axis
    is inside a projected face. Return a 3-D preimage in the minimizing tet.
    """
    xy = np.delete(vertices - origin, axis, axis=-1)

    def cross(a, b):
        return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]

    for i, j, k in combinations(range(vertices.shape[1]), 3):
        a, b, c = xy[:, i], xy[:, j], xy[:, k]
        weights = np.column_stack((cross(b, c), cross(c, a), cross(a, b)))
        inside = (np.all(weights >= 0, axis=1) | np.all(weights <= 0, axis=1)) & (
            weights.sum(1) != 0
        )
        if inside.any():
            index = int(inside.argmax())
            w = weights[index]
            point = (w / w.sum()) @ vertices[index, [i, j, k]]
            return 0.0, index, point
    best = math.inf
    for i, j in combinations(range(vertices.shape[1]), 2):
        start = xy[:, i]
        vector = xy[:, j] - start
        length = (vector * vector).sum(1)
        u = np.divide(
            -(start * vector).sum(1),
            length,
            out=np.zeros_like(length),
            where=length > 0,
        ).clip(0, 1)
        radius = np.linalg.norm(start + vector * u[:, None], axis=1)
        pos = int(radius.argmin())
        if radius[pos] < best:
            best = float(radius[pos])
            index = pos
            point = (1 - u[pos]) * vertices[pos, i] + u[pos] * vertices[pos, j]
    return best, index, point


def cylinder_frame(shape):
    z = np.asarray(shape[4:7], dtype=float)
    length = np.linalg.norm(z)
    z /= length
    x = np.cross(np.eye(3)[np.argmin(np.abs(z))], z)
    x /= np.linalg.norm(x)
    return np.column_stack((x, np.cross(z, x), z)), length


def _bore(observed, vertices, probe, axis, envelope, offset, ids, frame=None):
    shape = probe[1]
    radius, index, point = closest_to_axis(
        vertices, axis, shape[1:4] if frame is None else 0.0
    )
    if radius >= observed.get("minimum_radius_mm", math.inf):
        return
    intrusion = max(0.0, shape[-1] - radius)
    observed.update(minimum_radius_mm=radius, radial_intrusion_mm=intrusion)
    if intrusion <= EPS_MM:
        return
    # Move from the minimizing edge/face into material. Keep the radial
    # deficit separate: the deepest sampled 3-D margin may be cap-limited.
    center = vertices[index].mean(axis=0)
    step = min(
        0.01, intrusion / (2 * max(intrusion, float(np.linalg.norm(center - point))))
    )
    xyz = point + step * (center - point)
    if frame is not None:
        xyz = xyz @ frame.T + shape[1:4]
    value = float(depth(xyz, probe, envelope))
    if value > max(observed["depth_mm"], EPS_MM):
        observed.update(
            depth_mm=value,
            witness={
                "index": offset + int(ids[index]),
                "xyz_mm": xyz.tolist(),
                "entity": "tetrahedron",
            },
        )


def needs_review(results):
    return any(
        r["witness"] or r.get("radial_intrusion_mm", 0) > EPS_MM
        for r in results.values()
    )


def margin(points, shape):
    """Positive strictly inside. Minimum distance to a primitive constraint in mm."""
    kind, x, y, z, *dims = shape
    p = points - [x, y, z]
    if kind == "sphere":
        return dims[0] - np.linalg.norm(p, axis=-1)
    if kind == "torus":
        return dims[1] - np.hypot(np.hypot(p[..., 0], p[..., 1]) - dims[0], p[..., 2])
    if kind == "prism":
        radius, height, n, angle = dims
        value = np.minimum(p[..., 2], height - p[..., 2])
        for i in range(n):
            a = math.radians(angle) + (i + 0.5) * math.tau / n
            side = (
                radius * math.cos(math.pi / n)
                - p[..., 0] * math.cos(a)
                - p[..., 1] * math.sin(a)
            )
            value = np.minimum(value, side)
        return value
    if kind == "box":
        return np.minimum(p, dims - p).min(axis=-1)
    if kind == "rotbox":
        w, h, d, angle = dims
        a = math.radians(angle)
        c, s = math.cos(a), math.sin(a)
        u, v = c * p[..., 0] + s * p[..., 1], -s * p[..., 0] + c * p[..., 1]
        return np.minimum(
            np.minimum(w / 2 - abs(u), h / 2 - abs(v)),
            np.minimum(p[..., 2], d - p[..., 2]),
        )
    if kind in ("cylinder", "frustum"):
        axis = np.asarray(dims[:3], dtype=float)
        length = np.linalg.norm(axis)
        direction = axis / length
        t = p @ direction
        radial = np.linalg.norm(p - t[..., None] * direction, axis=-1)
        slope = (dims[-1] - dims[3]) / length
        side = (dims[3] + slope * t - radial) / math.hypot(1, slope)
        return np.minimum(side, np.minimum(t, length - t))
    axis = "xyz".index(kind[-1])
    axial = p[..., axis]
    radial = np.hypot(p[..., (axis + 1) % 3], p[..., (axis + 2) % 3])
    depth = np.minimum(np.minimum(axial, dims[0] - axial), dims[-1] - radial)
    if kind.startswith("ring_"):
        depth = np.minimum(depth, radial - dims[1])
    return depth


def depth(points, probe, envelope):
    want, shape, holes = probe
    value = margin(points, shape)
    for hole in holes:
        value = np.minimum(value, -margin(points, hole))
    if want == "void":
        value = np.minimum(value, margin(points, envelope))
    return value


def _witness_samples(vertices, void):
    center = vertices.mean(axis=1)
    yield center
    i, j = np.triu_indices(vertices.shape[1], 1)
    # A positive convex combination of every tet vertex is strictly in material.
    # For keep-in regions, a surface strictly inside required material witnesses
    # missing material on its exterior side. Never count mere boundary contact.
    for a, b in zip(i, j, strict=True):
        middle = (vertices[:, a] + vertices[:, b]) / 2
        yield 0.95 * middle + 0.05 * center if void else middle
    for vertex in vertices.transpose(1, 0, 2):
        yield 0.999 * vertex + 0.001 * center if void else vertex


def mesh_fixtures(spec, values):
    bounds, probes = requirements(spec, values)
    for name in spec.get("cad_only", []):
        del probes[name]
    return bounds, probes


def screen(points, cells, surface, spec, values):
    """Report sampled lower bounds, not an all-clear proof for unsampled space."""
    bounds, probes = mesh_fixtures(spec, values)
    envelope = ["box", *bounds[:3], *(np.subtract(bounds[3:], bounds[:3]).tolist())]
    results = {}
    for void, table in ((True, cells), (False, surface)):
        selected = {k: p for k, p in probes.items() if (p[0] == "void") == void}
        for name, p in selected.items():
            results[name] = {
                "expect": p[0],
                "depth_mm": 0.0,
                "witness": None,
                "samples": 0,
            }
            if bore_axis(p) is not None:
                results[name]["axial_cells"] = 0
        if not selected:
            continue
        for offset in range(0, len(table), 8192):
            vertices = points[table[offset : offset + 8192]]
            for name, probe in selected.items():
                axis = bore_axis(probe)
                if axis is not None:
                    shape = probe[1]
                    if shape[0] == "cylinder":
                        frame, upper = cylinder_frame(shape)
                        local = (vertices - shape[1:4]) @ frame
                        lower = 0.0
                    else:
                        frame = None
                        local = vertices
                        start = shape[axis + 1]
                        lower = max(bounds[axis], start)
                        upper = min(bounds[axis + 3], start + shape[4])
                    for ids, clipped in clipped_groups(local, axis, lower, upper):
                        results[name]["axial_cells"] += len(ids)
                        _bore(
                            results[name],
                            clipped,
                            probe,
                            axis,
                            envelope,
                            offset,
                            ids,
                            frame,
                        )
            for samples in _witness_samples(vertices, void):
                for name, probe in selected.items():
                    observed = results[name]
                    observed["samples"] += len(samples)
                    depths = depth(samples, probe, envelope)
                    pos = int(depths.argmax())
                    value = float(depths[pos])
                    if not math.isfinite(value):
                        raise ValueError("nonfinite fixture depth")
                    if value > max(EPS_MM, observed["depth_mm"]):
                        observed.update(
                            depth_mm=value,
                            witness={
                                "index": offset + pos,
                                "xyz_mm": samples[pos].tolist(),
                                "entity": "tetrahedron" if void else "triangle",
                            },
                        )
    if any(not r["samples"] for r in results.values()):
        raise ValueError("empty mesh fixture screen")
    return {
        "method": METHOD,
        "regions": results,
        "max_depth_mm": max(r["depth_mm"] for r in results.values()),
        "status": "review" if needs_review(results) else "no_witness",
    }


def validate_screen(report, case, mesh):
    bounds, probes = mesh_fixtures(case["spec"], case["values"])
    envelope = ["box", *bounds[:3], *np.subtract(bounds[3:], bounds[:3]).tolist()]
    if report.get("method") != METHOD or set(report.get("regions", {})) != set(probes):
        raise ValueError("missing local evidence")
    peak = 0.0
    for name, probe in probes.items():
        r = report["regions"][name]
        void = probe[0] == "void"
        count = mesh["elements"] if void else mesh["audit"]["boundary_triangles"]
        if r["expect"] != probe[0] or r["samples"] != count * (11 if void else 7):
            raise ValueError("invalid local sample coverage")
        if bore_axis(probe) is not None:
            n = r.get("axial_cells")
            if (
                type(n) is not int
                or not 0 <= n <= count
                or (n > 0) != ("minimum_radius_mm" in r)
            ):
                raise ValueError("incomplete bore coverage")
        elif "axial_cells" in r:
            raise ValueError("unexpected axial coverage")
        if bore_axis(probe) is not None and "minimum_radius_mm" in r:
            radius = r.get("minimum_radius_mm")
            if (
                type(radius) not in (int, float)
                or not math.isfinite(radius)
                or radius < 0
                or r.get("radial_intrusion_mm") != max(0.0, probe[1][-1] - radius)
            ):
                raise ValueError("invalid bore evidence")
        elif "radial_intrusion_mm" in r or "minimum_radius_mm" in r:
            raise ValueError("unexpected bore evidence")
        w = r["witness"]
        if w is None:
            if r["depth_mm"] != 0:
                raise ValueError("missing local witness")
            continue
        xyz = np.asarray(w["xyz_mm"], dtype=float)
        if (
            xyz.shape != (3,)
            or not np.isfinite(xyz).all()
            or type(w["index"]) is not int
            or not 0 <= w["index"] < count
            or w["entity"] != ("tetrahedron" if void else "triangle")
        ):
            raise ValueError("invalid local witness")
        value = float(depth(xyz, probe, envelope))
        if value <= EPS_MM or not math.isclose(value, r["depth_mm"], abs_tol=1e-10):
            raise ValueError("inconsistent local witness depth")
        peak = max(value, peak)
    if report["max_depth_mm"] != peak or report["status"] != (
        "review" if needs_review(report["regions"]) else "no_witness"
    ):
        raise ValueError("inconsistent local verdict")
