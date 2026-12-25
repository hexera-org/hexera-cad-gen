"""Mesh the diametral section through the loaded lug and solve in isolation."""

import math
import sys
from pathlib import Path

import gmsh
import numpy as np

from ..strict import key, loads
from . import attachment, lug_section


def mesh(radius, fillet, web, base, divisions):
    m = gmsh.model
    g = m.geo
    m.add("root")
    r, f, w = radius, fillet, radius + web
    low, high = 0.22, 3.23
    pts = [
        (-w, -base),
        (w, -base),
        (w, 0),
        (r + f, 0),
        (r, f),
        (r, 3.3),
        (r - 0.1, 3.4),
        (-r + 0.1, 3.4),
        (-r, 3.3),
        (-r, high),
        (-r, low),
        (-r, f),
        (-r - f, 0),
        (-w, 0),
    ]
    nodes = [g.addPoint(x, y, 0) for x, y in pts]
    lines = []
    for i, start in enumerate(nodes):
        end = nodes[(i + 1) % len(nodes)]
        if i in (3, 11):
            center = g.addPoint((r + f) * (1 if i == 3 else -1), f, 0)
            lines.append(g.addCircleArc(start, center, end))
        else:
            lines.append(g.addLine(start, end))
    surface = g.addPlaneSurface([g.addCurveLoop(lines)])
    g.synchronize()
    for i in (3, 11):
        m.mesh.setTransfiniteCurve(lines[i], divisions + 1)

    def size(dim, tag, x, y, z, lc):
        distance = max(0, math.hypot(abs(x) - r, y) - f)
        return min(1.25, math.pi * f / (2 * divisions) + 0.45 * distance)

    m.mesh.setSizeCallback(size)
    try:
        m.mesh.generate(2)
    finally:
        m.mesh.removeSizeCallback()
    m.mesh.setOrder(2)
    ids, coords, _ = m.mesh.getNodes()
    xyz = np.asarray(coords).reshape(-1, 3)
    # Exclude the two isolated arc-center construction points.
    elements = m.mesh.getElementsByType(9, surface)[1].reshape(-1, 6)
    used = np.unique(elements)
    xy = xyz[np.argsort(ids)[np.searchsorted(np.sort(ids), used)], :2]

    def edges(i):
        return np.searchsorted(
            used, m.mesh.getElementsByType(8, lines[i])[1].reshape(-1, 3)
        )

    roots = np.vstack([edges(i) for i in (3, 11)])
    if len(roots) != 2 * divisions:
        raise ValueError("missing fillet edges")
    return xy, np.searchsorted(used, elements), edges(9), roots, low, high


def run(request):
    gmsh.initialize(["lug-section"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("General.NumThreads", 1)
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    r, f, web, base, force = (
        request[k] for k in ("radius_mm", "root_mm", "web_mm", "base_mm", "force_n")
    )
    if not (
        2.9 <= r <= 5
        and 0.1 <= f <= 0.2
        and 2 <= web <= 5
        and 3 <= base <= 8
        and 0 < force <= 5000
    ):
        raise ValueError("unsupported section")
    rows = []
    for n in (4, 8, 12):
        xy, triangles, loaded, roots, lo, hi = mesh(r, f, web, base, n)
        results = lug_section.solve(
            xy,
            triangles,
            loaded,
            roots,
            r,
            base,
            lo,
            hi,
            force,
            request["modulus_mpa"],
            request["nu"],
        )
        rows.append(
            {"divisions": n, "nodes": len(xy), "elements": len(triangles), **results}
        )
        gmsh.model.remove()
    return {"request_id": key(request), "meshes": rows}


if __name__ == "__main__":
    Path("/work/section.json").write_bytes(attachment.encode(run(loads(sys.argv[1]))))
