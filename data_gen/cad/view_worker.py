"""Sandbox-only topology screening and orthographic software rasterization."""

import hashlib
import json
import sys
from pathlib import Path

import gmsh
import numpy as np

from . import walls
from .viewport import SIDE, camera, layout


def nearby(hits, selected, span):
    """Keep baseline order. Revisit skipped hits using the smaller local scale."""
    extra = []
    for hit in hits:
        if all(
            np.linalg.norm(np.subtract(hit["point_mm"], old["point_mm"]))
            > span * min(0.004, 0.5 * hit["relative_size"], 0.5 * old["relative_size"])
            for old in selected + extra
        ):
            extra.append(hit)
            if len(extra) == 4:
                break
    return extra


def inner_shells(bodies):
    """Find shells strictly enclosed by a larger shell's box, independent of tag order."""
    m = gmsh.model
    hits = []
    for _, tag in bodies:
        _, groups = m.occ.getSurfaceLoops(tag)
        if not groups:
            raise ValueError("missing shell")
        if len(groups) == 1:
            continue
        boxes = []
        for group in groups:
            bounds = np.array([m.getBoundingBox(2, abs(int(f))) for f in group])
            boxes.append((bounds[:, :3].min(axis=0), bounds[:, 3:].max(axis=0)))
        outer = max(boxes, key=lambda box: np.linalg.norm(box[1] - box[0]))
        for box in boxes:
            if box is outer:
                continue
            lo, hi = box
            if not (np.all(lo > outer[0]) and np.all(hi < outer[1])):
                raise ValueError("ambiguous shell nesting")
            hits.append(
                {
                    "kind": "inner_shell",
                    "point_mm": ((lo + hi) / 2).tolist(),
                    "extent_mm": (hi - lo).tolist(),
                }
            )
    return hits


def review_queue(items):
    """Keep a single witness per location, in priority order."""
    queue = []
    for item in items:
        if all(
            np.linalg.norm(np.subtract(item["point_mm"], old["point_mm"])) > 1e-5
            for old in queue
        ):
            queue.append(item)
    return queue


def extended_screen(bodies, span, hits, selected):
    extra = []
    try:
        shells = inner_shells(bodies)
        extra.extend(shells[:4])
        shell_count = len(shells)
    except Exception:  # noqa: BLE001 - OCC errors must not imply zero cavities
        shell_count = None
    wall = {"status": "unverified"}
    if len(bodies) == 1:
        try:
            wall = walls.screen(bends=True, cones=True)
        except Exception:  # noqa: BLE001 - keep failed kernel evidence unverified
            wall = {"status": "unverified"}
    if wall["status"] == "fail":
        extra.append(
            {
                "kind": "thin_material",
                "point_mm": np.mean([wall["from_mm"], wall["to_mm"]], axis=0).tolist(),
                "measured_mm": wall["measured_mm"],
            }
        )
    local = nearby(hits, selected, span)
    review = review_queue(extra + selected)
    expanded = review_queue(review + local)
    return {
        "inner_shell_count": shell_count,
        "wall_screen": wall,
        "review": review,
        "nearby": expanded[len(review) :],
        "remaining_small_hits": len(hits)
        - sum(
            f["kind"] in ("small_body", "small_face", "short_edge") for f in expanded
        ),
        "shells_truncated": shell_count is not None and shell_count > 4,
    }


def screen(span, extended=False):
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
    hits.sort(key=lambda h: h["rank"])
    for hit in hits:
        if all(
            np.linalg.norm(np.subtract(hit["point_mm"], old["point_mm"])) > span * 0.004
            for old in selected
        ):
            selected.append(hit)
            if len(selected) == 8:
                break
    return {
        "findings": selected,
        "raw_hits": len(hits),
        "omitted_hits": len(hits) - len(selected),
        **(
            {
                "extended": extended_screen(
                    gmsh.model.getEntities(3), span, hits, selected
                )
            }
            if extended
            else {}
        ),
    }


class MeshBudgetExceeded(ValueError):
    pass


def triangles(span, detail):
    for name, val in [
        ("Mesh.MeshSizeMin", span / (320 if detail else 120)),
        ("Mesh.MeshSizeMax", span / 12),
        ("Mesh.MeshSizeFromCurvature", 80 if detail else 44),
        ("General.NumThreads", 1),
    ]:
        gmsh.option.setNumber(name, val)
    mesh = gmsh.model.mesh
    mesh.generate(2)
    ids, xyz, _ = mesh.getNodes()
    types, _, nodes = mesh.getElements(2)
    if list(types) != [2] or not len(nodes[0]):
        raise ValueError("unsupported tessellation")
    if len(nodes[0]) > 300000:
        raise MeshBudgetExceeded("too many triangles")
    faces = gmsh.model.getEntities(2)
    groups = [mesh.getElementsByType(2, tag)[1] for _, tag in faces]
    if not all(len(g) for g in groups) or sum(map(len, groups)) != len(nodes[0]):
        raise ValueError("missing face tessellation")
    order = ids.argsort()
    index = order[np.searchsorted(ids[order], np.concatenate(groups))]
    owners = np.repeat([tag for _, tag in faces], [len(g) // 3 for g in groups])
    return xyz.reshape(-1, 3)[index].reshape(-1, 3, 3), owners


def surface_normals(owners):
    """Reparametrize shared nodes separately on each trimmed CAD face."""
    m = gmsh.model
    values = np.zeros((len(owners), 3, 3))
    tags, starts, counts = np.unique(owners, return_index=True, return_counts=True)
    for tag, start, count in zip(tags, starts, counts, strict=True):
        tag = int(tag)
        if m.getType(2, tag) == "Plane":
            continue
        nodes, _, uv = m.mesh.getNodes(2, tag, includeBoundary=True)
        elements = m.mesh.getElementsByType(2, tag)[1]
        order = nodes.argsort()
        idx = order[np.searchsorted(nodes[order], elements)]
        if len(uv) != 2 * len(nodes) or not np.array_equal(nodes[idx], elements):
            raise ValueError("invalid face parameters")
        normals = m.getNormal(tag, uv).reshape(-1, 3)[idx].reshape(-1, 3, 3)
        if not np.isfinite(normals).all():
            raise ValueError("invalid CAD normal")
        values[start : start + count] = normals
    return values


def colors(normals, depth, face, mode):
    if mode == "normals":
        return ((normals + 1) * 127.5).astype(np.uint8)
    if mode == "faces":
        return (60 + (face[:, :, None] * [71, 109, 137]) % 165).astype(np.uint8)
    if mode == "depth":
        values = np.where(face > 0, depth, 0)
        if face.any():
            z = values[face > 0]
            values = (values - z.min()) / max(float(np.ptp(z)), 1e-6)
        return (45 + values.clip(0, 1)[:, :, None] * [175, 175, 175]).astype(np.uint8)
    if mode == "studio":
        shade = (
            0.38
            + 0.34 * normals[:, :, 2]
            + 0.25 * np.maximum(0, normals @ [-0.6, -0.64, 0.48])
        )
    elif mode == "legacy":
        shade = 0.63 + 0.36 * (normals @ [-0.48, -0.64, 0.6])
    else:
        light = {
            "left": [-0.98, 0, 0.19],
            "right": [0.98, 0, 0.19],
            "above": [0, -0.98, 0.19],
            "below": [0, 0.98, 0.19],
        }[mode]
        shade = 0.5 + 0.48 * (normals @ light)
    return (shade[:, :, None] * [136, 194, 232]).astype(np.uint8)


def project(tris, owners, direction, focus, width, options, vertices):
    side = 641 if options.get("detail") else SIDE
    eye = np.array(direction, dtype=float)
    eye /= np.linalg.norm(eye)
    right = np.cross([0, 1, 0] if abs(eye[2]) > 0.999 else [0, 0, 1], eye)
    right /= np.linalg.norm(right)
    down = np.cross(right, eye)
    basis = np.array([right, down, eye])
    pts = (tris - focus) @ basis.T * (side / width) + [
        (side - 1) / 2,
        (side - 1) / 2,
        0,
    ]
    depth = np.full((side, side), -np.inf)
    normals = np.zeros((side, side, 3))
    shading = normals if vertices is None else np.zeros_like(normals)
    if vertices is not None:
        vertices = vertices @ basis.T
    face = np.zeros((side, side), dtype=np.int64)
    cut = options.get("cutaway", False)
    # Cull before the Python loop, especially for magnified details.
    uvs = pts[:, 1:] - pts[:, :1]
    ns = np.cross(uvs[:, 0], uvs[:, 1])
    lo = np.ceil(pts[:, :, :2].min(axis=1)).clip(0, side).astype(int)
    hi = (np.floor(pts[:, :, :2].max(axis=1)) + 1).clip(0, side).astype(int)
    active = (np.abs(ns[:, 2]) >= 1e-10) & (hi > lo).all(axis=1)
    if cut:
        active &= pts[:, :, 2].min(axis=1) <= 0
    for i in np.flatnonzero(active):
        a = pts[i, 0]
        tag = owners[i]
        u, v = uvs[i]
        n = ns[i]
        x, y = lo[i]
        X, Y = hi[i]
        dy, dx = np.ogrid[y:Y, x:X]
        dx, dy = dx - a[0], dy - a[1]
        s = (dx * v[1] - dy * v[0]) / n[2]
        t = (dy * u[0] - dx * u[1]) / n[2]
        z = a[2] + s * u[2] + t * v[2]
        tile = depth[y:Y, x:X]
        mask = (s >= -1e-9) & (t >= -1e-9) & (s + t <= 1 + 1e-9) & (z > tile)
        if cut:
            mask &= z <= 0
        tile[mask] = z[mask]
        face[y:Y, x:X][mask] = tag
        flat = n * np.sign(n[2]) / np.linalg.norm(n)
        normals[y:Y, x:X][mask] = flat
        if vertices is not None and mask.any():
            # Keep the facet normal at singularities and large normal changes.
            dots = vertices[i] @ flat
            if np.all(dots > 0.94) or np.all(dots < -0.94):
                base, b, c = vertices[i] * np.sign(dots[0])
                interpolated = (
                    base + s[mask, None] * (b - base) + t[mask, None] * (c - base)
                )
                interpolated /= np.linalg.norm(interpolated, axis=1)[:, None]
                interpolated[interpolated[:, 2] < 0] = flat
                shading[y:Y, x:X][mask] = interpolated
            else:
                shading[y:Y, x:X][mask] = flat
    cropped = bool(np.any((pts[:, :, :2] < -0.5) | (pts[:, :, :2] > side - 0.5)))
    return basis, normals, depth, face, cropped, shading


def step_edges(face, depth, normals, axis):
    # Neighboring parallel faces can have identical color despite a shallow
    # recess. Measure separation normal to the tangent plane, not raw delta Z:
    # a continuous, tilted plane split into CAD faces must not acquire a seam.
    lo, hi = (slice(None, -1), slice(1, None))
    tags = face.swapaxes(0, axis)
    changed = (tags[lo] != tags[hi]) & (tags[lo] > 0) & (tags[hi] > 0)
    result = np.zeros_like(changed)
    if changed.any():
        z = depth.swapaxes(0, axis)
        delta = z[hi][changed] - z[lo][changed]
        n = normals.swapaxes(0, axis)
        a, b = n[lo][changed], n[hi][changed]
        aligned = np.linalg.norm(a - b, axis=1) < 1e-5
        result[changed] = aligned & (np.abs(a[:, 1 - axis] + delta * a[:, 2]) > 0.01)
    return result.swapaxes(0, axis)


def panel(projection, mode, edges):
    basis, normals, depth, face, cropped, shading = projection
    side = len(depth)
    visible = np.isfinite(depth)
    rgb = colors(shading, depth, face, mode)
    rgb[~visible] = [245, 248, 252]
    tones = rgb[visible].astype(float).mean(axis=1)
    contrast = float(np.ptp(tones)) if tones.size else 0.0
    interior = visible.copy()
    if edges:
        for axis in (0, 1):
            sharp = (np.diff(face, axis=axis) != 0) & (
                np.linalg.norm(np.diff(normals, axis=axis), axis=2) > 0.12
            )
            cuts = np.abs(np.diff(np.where(visible, depth, 0), axis=axis)) > 6
            cuts |= step_edges(face, depth, normals, axis)
            line = np.pad(
                sharp | cuts, ((0, 1), (0, 0)) if axis == 0 else ((0, 0), (0, 1))
            )
            rgb[line] = [26, 46, 66]
            interior[line] = False
    counts = np.bincount(face[interior & (normals[:, :, 2] >= 0.25)])
    resolved = set(np.flatnonzero(counts >= 16).tolist())
    seen = set(np.unique(face[visible]).tolist())
    count = int(visible.sum())
    warnings = []
    if count < side**2 * 0.01:
        warnings.append("low_occupancy" if count else "empty")
    if cropped:
        warnings.append("cropped")
    if count and not resolved:
        warnings.append("no_resolved_face")
    if count and contrast < 10:
        warnings.append("flat_tone")
    return (
        rgb,
        {
            "basis": basis.tolist(),
            "mode": mode,
            "depth_range_px": float(np.ptp(depth[visible])) if count else None,
            "visible_pixels": count,
            "interior_pixels": int(interior.sum()),
            "tone_range": round(contrast, 3),
            "warnings": warnings,
            "faces_seen": len(seen),
            "faces_resolved": len(resolved),
        },
        seen,
        resolved,
    )


def cut_or_crop(options, views):
    return options.get("cutaway", False) or any(
        set(v["warnings"]) - {"flat_tone"} for v in views.values()
    )


def followups(tags, owners, tris, span):
    """Aim at a triangle interior, not a centroid that could lie in a hole."""
    suggestions = []
    for tag in tags[:3]:
        group = tris[owners == tag]
        normals = np.cross(group[:, 1] - group[:, 0], group[:, 2] - group[:, 0])
        areas = np.linalg.norm(normals, axis=1)
        i = areas.argmax()
        if areas[i] <= 0:
            continue
        extent = np.linalg.norm(np.ptp(group.reshape(-1, 3), axis=0))
        query = {
            "direction": (normals[i] / areas[i]).tolist(),
            "focus_mm": group[i].mean(axis=0).clip(-1e8, 1e8).tolist(),
            "detail": True,
            "zoom": min(32.0, max(1.0, float(0.8 * span / extent))),
            "mode": "faces",
            "edges": False,
        }
        suggestions.append({"face": tag, "camera": camera(query)})
    return suggestions


def tessellate(span, detail):
    try:
        return (*triangles(span, detail), False)
    except MeshBudgetExceeded:
        if not detail:
            raise
        gmsh.model.mesh.clear()
        return (*triangles(span, False), True)


def main(options, extended=False):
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
    facts = {"bounds_mm": bounds, "solids": len(bodies), **screen(span, extended)}
    if options is not None:
        camera(options)
        tris, owners, limited = tessellate(span, options.get("detail", False))
        focus = np.array(options.get("focus_mm", (lo + hi) / 2))
        width = span * 1.05 / options.get("zoom", 1)
        views, cols = layout(options)
        seen = set()
        resolved = set()
        images = []
        facts.update(
            focus_mm=focus.tolist(),
            width_mm=width,
            views={},
            panel_order=list(views),
            side=641 if options.get("detail") else SIDE,
            camera=options,
            mode=options.get("mode", "studio"),
            triangles=len(tris),
            detail_limited=limited,
            mesh_sha256=hashlib.sha256(tris.tobytes() + owners.tobytes()).hexdigest(),
        )
        compare = facts["mode"] == "compare"
        vertices = surface_normals(owners) if options.get("cad_normals") else None
        projection = None
        for name, direction in views.items():
            if not compare or projection is None:
                projection = project(
                    tris, owners, direction, focus, width, options, vertices
                )
            image, pose, visible, adequate = panel(
                projection,
                name if compare else facts["mode"],
                options.get("edges", not compare),
            )
            seen.update(visible)
            resolved.update(adequate)
            facts["views"][name] = pose
            if limited:
                pose["warnings"].append("detail_limited")
            images.append(image)
        tags = set(np.unique(owners).tolist())
        missing = sorted(tags - seen)
        weak = sorted(seen - resolved)
        facts["coverage"] = {
            "total_faces": len(tags),
            "resolved_faces": len(resolved),
            "unseen_count": len(missing),
            "weak_count": len(weak),
            "unseen_ids": missing[:512],
            "weak_ids": weak[:512],
            "truncated": max(len(missing), len(weak)) > 512,
            "followups": followups(missing + weak, owners, tris, span),
        }
        facts["status"] = (
            "incomplete"
            if missing or weak or cut_or_crop(options, facts["views"])
            else "sampled"
        )
        sheet = np.vstack(
            [np.hstack(images[i : i + cols]) for i in range(0, len(images), cols)]
        )
        sheet.tofile("/work/sheet.rgb")
    Path("/work/facts.json").write_text(json.dumps(facts, allow_nan=False))


if __name__ == "__main__":
    main(json.loads(sys.argv[1]), sys.argv[2:] == ["extended"])
