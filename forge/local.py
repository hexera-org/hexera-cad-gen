"""Local geometry witnesses on the reloaded linear mesh, independent of OCC."""

import math

import numpy as np

from .inspect import requirements

EPS_MM = 1e-7  # numerical contact band, not a manufacturing tolerance
METHOD = "linear-fixture-witness-v1"


def margin(points, shape):
    """Positive strictly inside. Minimum distance to a primitive constraint in mm."""
    kind, x, y, z, *dims = shape
    p = points - [x, y, z]
    if kind == "box":
        return np.minimum(p, dims - p).min(axis=-1)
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


def screen(points, cells, surface, spec, values):
    """Report sampled lower bounds, not an all-clear proof for unsampled space."""
    bounds, probes = requirements(spec, values)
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
        if not selected:
            continue
        for offset in range(0, len(table), 8192):
            vertices = points[table[offset : offset + 8192]]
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
        "status": "review"
        if any(r["witness"] for r in results.values())
        else "no_witness",
    }


def validate_screen(report, case, mesh):
    bounds, probes = requirements(case["spec"], case["values"])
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
        "review" if peak else "no_witness"
    ):
        raise ValueError("inconsistent local verdict")
