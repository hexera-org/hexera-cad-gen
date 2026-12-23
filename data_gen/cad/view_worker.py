"""Sandbox-only topology screening and orthographic software rasterization."""

import json
import sys
from pathlib import Path

import gmsh
import numpy as np

from .viewport import SIDE, VIEWS, camera


def screen(span):
    # Relative feature size, not an absolute manufacturing tolerance.
    hits = []
    for dim, kind, threshold in [
        (3, "small_body", 0.015),
        (2, "small_face", 0.01),
        (1, "short_edge", 0.004),
    ]:
        for entity in gmsh.model.getEntities(dim):
            size = gmsh.model.occ.getMass(*entity)
            if not np.isfinite(size) or size < 0:
                raise ValueError("bad mass")
            ratio = size ** (1 / dim) / span
            if 1e-9 < ratio < threshold:
                hits.append(
                    {
                        "kind": kind,
                        "point_mm": gmsh.model.occ.getCenterOfMass(*entity),
                        "relative_size": ratio,
                        "rank": ratio / threshold,
                    }
                )
    selected = []
    for hit in sorted(hits, key=lambda h: h["rank"]):
        if all(
            np.linalg.norm(np.subtract(hit["point_mm"], old["point_mm"])) > span * 0.004
            for old in selected
        ):
            selected.append(hit)
            if len(selected) == 8:
                break
    return {"findings": selected, "raw_hits": len(hits)}


def triangles(span):
    for name, val in [
        ("Mesh.MeshSizeMin", span / 80),
        ("Mesh.MeshSizeMax", span / 12),
        ("Mesh.MeshSizeFromCurvature", 36),
        ("General.NumThreads", 1),
    ]:
        gmsh.option.setNumber(name, val)
    mesh = gmsh.model.mesh
    mesh.generate(2)
    ids, xyz, _ = mesh.getNodes()
    types, _, nodes = mesh.getElements(2)
    if list(types) != [2] or not 0 < len(nodes[0]) <= 300000:
        raise ValueError("unsupported tessellation")
    order = ids.argsort()
    index = order[np.searchsorted(ids[order], nodes[0])]
    return xyz.reshape(-1, 3)[index].reshape(-1, 3, 3)


def render(tris, direction, focus, width, edges):
    eye = np.array(direction, dtype=float)
    eye /= np.linalg.norm(eye)
    right = np.cross([0, 1, 0] if abs(eye[2]) > 0.999 else [0, 0, 1], eye)
    right /= np.linalg.norm(right)
    down = np.cross(right, eye)
    basis = np.array([right, down, eye])
    pts = (tris - focus) @ basis.T * (SIDE / width) + [
        (SIDE - 1) / 2,
        (SIDE - 1) / 2,
        0,
    ]
    depth = np.full((SIDE, SIDE), -np.inf)
    normals = np.zeros((SIDE, SIDE, 3))
    for a, b, c in pts:
        u, v = b - a, c - a
        n = np.cross(u, v)
        if abs(n[2]) < 1e-10:
            continue
        x, y = np.maximum(0, np.ceil(np.minimum(np.minimum(a, b), c)[:2]).astype(int))
        X, Y = np.minimum(
            SIDE, np.floor(np.maximum(np.maximum(a, b), c)[:2]).astype(int) + 1
        )
        if X <= x or Y <= y:
            continue
        dy, dx = np.ogrid[y:Y, x:X]
        dx, dy = dx - a[0], dy - a[1]
        s = (dx * v[1] - dy * v[0]) / n[2]
        t = (dy * u[0] - dx * u[1]) / n[2]
        z = a[2] + s * u[2] + t * v[2]
        tile = depth[y:Y, x:X]
        mask = (s >= -1e-9) & (t >= -1e-9) & (s + t <= 1 + 1e-9) & (z > tile)
        tile[mask] = z[mask]
        normals[y:Y, x:X][mask] = n * np.sign(n[2]) / np.linalg.norm(n)
    visible = np.isfinite(depth)
    shade = 0.63 + 0.36 * (normals @ [-0.48, -0.64, 0.6])
    rgb = (shade[:, :, None] * [136, 194, 232]).astype(np.uint8)
    rgb[~visible] = [245, 248, 252]
    if edges:
        for axis in (0, 1):
            sharp = np.linalg.norm(np.diff(normals, axis=axis), axis=2) > 0.55
            cuts = np.abs(np.diff(np.where(visible, depth, 0), axis=axis)) > 6
            line = np.pad(
                sharp | cuts, ((0, 1), (0, 0)) if axis == 0 else ((0, 0), (0, 1))
            )
            rgb[line] = [26, 46, 66]
    return rgb, {"basis": basis.tolist(), "visible_pixels": int(visible.sum())}


def main(options):
    gmsh.initialize(["inspect"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    gmsh.model.occ.importShapes("/work/input.step")
    gmsh.model.occ.synchronize()
    bodies = gmsh.model.getEntities(3)
    if not bodies or len(gmsh.model.getEntities()) > 50000:
        raise ValueError("unsupported model")
    bounds = gmsh.model.getBoundingBox(-1, -1)
    lo, hi = np.array(bounds).reshape(2, 3)
    span = np.linalg.norm(hi - lo)
    if not 1e-5 < span <= 1e8:
        raise ValueError("invalid extent")
    facts = {"bounds_mm": bounds, "solids": len(bodies), **screen(span)}
    if options is not None:
        camera(options)
        tris = triangles(span)
        focus = np.array(options.get("focus_mm", (lo + hi) / 2))
        width = span * 1.05 / options.get("zoom", 1)
        views = {"custom": options["direction"]} if "direction" in options else VIEWS
        images = []
        facts.update(focus_mm=focus.tolist(), width_mm=width, views={})
        for name, direction in views.items():
            image, pose = render(
                tris, direction, focus, width, options.get("edges", True)
            )
            facts["views"][name] = pose
            images.append(image)
        sheet = np.vstack(
            [np.hstack(images[i : i + 3]) for i in range(0, len(images), 3)]
        )
        sheet.tofile("/work/sheet.rgb")
    Path("/work/facts.json").write_text(json.dumps(facts, allow_nan=False))


if __name__ == "__main__":
    main(json.loads(sys.argv[1]))
