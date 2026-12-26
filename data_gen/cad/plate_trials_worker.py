"""Quarantined plate mutations, geometry-driven section selection and one-edit trials."""

import math
import sys
from itertools import pairwise
from pathlib import Path

import gmsh
import numpy as np

from ..inspect import import_step
from ..recheck import stable_step
from ..strict import key, loads
from . import assembly_scene_worker as scene
from . import attachment, coupling_worker, difference, fit, slices

BORE = 2.25
GAUGE = 2.0
OCC = gmsh.model.occ


def stations(profile):
    if profile not in ((4, 18.0, 6.0), (6, 25.0, 7.0)):
        raise ValueError("unsupported plate profile")
    n, r, _ = profile
    return [
        [r * math.cos(a), r * math.sin(a)]
        for a in (math.tau * (i + 0.5) / n for i in range(n))
    ]


def reopen(path):
    gmsh.clear()
    (body,) = OCC.importShapes(str(path), format="step")
    OCC.synchronize()
    return body


def write_step(path, body):
    OCC.synchronize()
    if gmsh.model.getEntities(3) != [body]:
        raise ValueError("unexpected study bodies")
    volume = OCC.getMass(*body)
    gmsh.write(str(path))
    raw = stable_step(path.read_bytes())
    path.write_bytes(raw)
    body = reopen(path)
    if not math.isclose(volume, OCC.getMass(*body), rel_tol=1e-8):
        raise ValueError("plate did not round trip")
    return body, attachment.digest(raw)


def drill(body, xy, radius):
    cutter = (3, OCC.addCylinder(*xy, -8, 0, 0, 10, radius))
    (cut,), _ = OCC.cut([body], [cutter])
    return cut


def mutate(body, xy, kind, t):
    x, y = xy
    if kind == "overcut":
        return drill(body, xy, BORE + 0.38)
    if kind == "web":
        # Thin transverse disk hidden between fixed quarter-depth samples.
        plug = OCC.addCylinder(x, y, -0.37 * t, 0, 0, 0.16, BORE + 0.12)
    elif kind == "shallow":
        plug = OCC.addCylinder(x, y, -0.64 * t, 0, 0, 0.035, BORE + 0.12)
    elif kind == "tongue":
        plug = OCC.addBox(x - 0.42, y - 2.55, -0.19 * t, 0.84, 1.21, 0.22)
    elif kind == "pinch":
        plug = OCC.addBox(x - 2.5, y - 0.33, -0.78 * t, 0.64, 0.66, 0.17)
    elif kind == "lip":
        plug = OCC.addBox(x + 1.12, y - 0.85, -0.52 * t, 1.32, 1.7, 0.38)
    elif kind == "sleeve":
        plug = OCC.addCylinder(x, y, -0.83 * t, 0, 0, 0.48, BORE + 0.12)
    else:
        raise ValueError("unsupported stock change")
    (changed,), _ = OCC.fuse([body], [(3, plug)])
    return drill(changed, xy, 1.62) if kind == "sleeve" else changed


def events(body, t):
    # Sample midpoints between horizontal boundary events. No bolt positions,
    # expected defect depths or gauge outcomes are supplied to the renderer.
    levels = {-t, 0.0}
    for face in gmsh.model.getBoundary([body], oriented=False):
        if gmsh.model.getType(*face) == "Plane":
            lo, hi = OCC.getBoundingBox(*face)[2::3]
            if hi - lo < 1e-4:
                levels.add(round((hi + lo) / 2, 5))
    levels = sorted(levels)
    if len(levels) > 16 or levels[0] != -t or levels[-1] != 0:
        raise ValueError("unsupported depth coverage")
    return levels


def sections(root, stem, body, t, width):
    depths = [(a + b) / 2 for a, b in pairwise(events(body, t))]
    views = {}
    for mode, planes in [("middle", [-t / 2]), ("sweep", depths)]:
        union = np.full((560, 560, 3), 248, np.uint8)
        for z in planes:
            rgb, _ = scene.section(
                {"plate": body}, "z", [0.0, 0.0, z], width, ["plate"], 560
            )
            np.minimum(union, rgb, out=union)
        image = slices.png(union)
        name = f"{stem}-{mode}.png"
        (root / name).write_bytes(image)
        views[mode] = {
            "depths_mm": planes,
            "image": name,
            "sha256": attachment.digest(image),
        }
    return views


def inspect(body, points, *, allow_contact=False):
    rows = []
    for x, y in points:
        gauge = coupling_worker.gauge((x, y, -8), (0, 0, 10), GAUGE, {"plate": body})[
            "plate"
        ]
        status = fit.verdict(gauge, 0)
        if status not in ("clear", "interference") and not (
            allow_contact and status == "contact_or_unresolved"
        ):
            raise ValueError("ambiguous gauge")
        rows.append(gauge)
    return rows


def compare(path, reference):
    candidate = reopen(path)
    (base,) = OCC.importShapes(str(reference), format="step")
    return difference.measure(
        [base], [candidate], {"windows": [], "mode": "either", "minimum_change_mm3": 0}
    )


def intact(facts):
    return not (
        facts["solids"] != 1
        or facts["shells"] != 1
        or facts["loose_entities"]
        or facts["edge_incidence_errors"]
        or facts["faces"] > 512
    )


def single(path):
    facts = import_step(path)
    if not intact(facts):
        raise ValueError("expected one intact plate")
    return facts


def aligned_sections(root, source, candidate, t, width, delta):
    """Post-measurement sections. Difference BEFORE projection, not after."""
    first = reopen(source)
    (second,) = OCC.importShapes(str(candidate), format="step")
    OCC.synchronize()
    levels = sorted(set(events(first, t)) | set(events(second, t)))
    # Always reserve room for both signed residuals, including curved changes
    # with no planar boundary events. Do not section on a planar boundary.
    depths = [(a + b) / 2 for a, b in pairwise(levels)]
    for sign in ("added", "removed"):
        piece = delta[sign]
        if piece["pieces"]:
            z = piece["largest_centroid_mm"][2]
            if -t < z < 0 and all(abs(z - v) > 1e-5 for v in levels + depths):
                depths.append(z)
    if not 1 <= len(depths) <= 17:
        raise ValueError("aligned section budget exceeded")
    rows = []
    for i, z in enumerate(sorted(depths)):
        masks = []
        for body in (first, second):
            rgb, _ = scene.section(
                {"plate": body}, "z", [0.0, 0.0, z], width, ["plate"], 560
            )
            masks.append(rgb[:, :, 0] != 248)
        a, b = masks
        labels = np.where(a, np.where(b, 1, 3), np.where(b, 2, 0))
        raw = slices.png(slices.PALETTE[labels])
        name = f"depth-{i:02}.png"
        (root / name).write_bytes(raw)
        rows.append(
            {
                "image": name,
                "sha256": attachment.digest(raw),
                "z_mm": z,
                "added_pixels": int((labels == 2).sum()),
                "removed_pixels": int((labels == 3).sum()),
            }
        )
    return rows


def revision(root, request, source, points):
    candidate = root / "candidate.step"
    if attachment.digest(candidate.read_bytes()) != request["candidate_sha256"]:
        raise ValueError("changed candidate")
    _, r, t = request["profile"]
    width = 2 * r + 20
    result = {"request_id": key(request), "field_mm": width, "stations_mm": points}
    for stem, path in [("source", source), ("candidate", candidate)]:
        facts = import_step(path)
        if not intact(facts):
            return {
                "request_id": key(request),
                "unverified": stem + " topology",
                "facts": facts,
            }
        limit = r + 8
        if math.dist(facts["bounds"], [-limit, -limit, -t, limit, limit, 0]) > 1e-4:
            return {
                "request_id": key(request),
                "unverified": stem + " bounds or frame",
                "facts": facts,
            }
        body = reopen(path)
        views = sections(root, stem, body, t, width)
        result[stem] = {
            "facts": facts,
            "views": views,
            "gauges": inspect(body, points, allow_contact=stem == "candidate"),
        }
    result["delta"] = compare(candidate, source)
    result["aligned_sections"] = aligned_sections(
        root, source, candidate, t, width, result["delta"]
    )
    return result


def correct(root, source, points, items):
    if not 1 <= len(items) <= 9:
        raise ValueError("invalid trial count")
    results = []
    for j, item in enumerate(items):
        index = item["station"]
        if type(index) is not int or not 0 <= index < len(points):
            raise ValueError("invalid station")
        path = root / f"check-{j}.step"
        if attachment.digest(path.read_bytes()) != item["sha256"]:
            raise ValueError("changed trial input")
        body = reopen(path)
        before = inspect(body, points)
        if fit.verdict(before[index], 0) != "interference":
            raise ValueError("no independent cause for stock removal")
        # Clear all auxiliary gauge geometry before writing the isolated copy.
        body = drill(reopen(path), points[index], BORE)
        dest = root / f"recut-{j}.step"
        body, digest = write_step(dest, body)
        facts = single(dest)
        body = reopen(dest)
        after = inspect(body, points)
        results.append(
            {
                "sha256": digest,
                "gauges": after,
                "delta": compare(dest, source),
                "topology": facts,
            }
        )
    return results


def study(root, request):
    gmsh.initialize(["plate-pilot"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    source = root / "source.step"
    if attachment.digest(source.read_bytes()) != request["sha256"]:
        raise ValueError("wrong plate source")
    profile = tuple(request["profile"])
    points = stations(profile)
    if "candidate_sha256" in request:
        return revision(root, request, source, points)
    if "corrections" in request:
        return {
            "request_id": key(request),
            "results": correct(root, source, points, request["corrections"]),
        }
    n, r, t = profile
    width = 2 * r + 20
    body = reopen(source)
    result = {
        "request_id": key(request),
        "stations_mm": points,
        "field_mm": width,
        "reference": sections(root, "source", body, t, width),
        "reference_gauges": inspect(body, points),
        "cases": [],
    }
    trials = [
        [],
        *([(i, ("web", "lip", "sleeve")[i % 3])] for i in range(n)),
        [(1, "overcut")],
        [(0, "lip"), (n - 1, "web")],
    ]
    # Separate transfer set: different depth, thickness, direction and station.
    first_transfer = len(trials)
    trials.extend(
        [[(i, ("tongue", "shallow", "pinch")[(i + 1) % 3])] for i in range(n)]
    )
    for index, edits in enumerate(trials):
        stem = f"sample-{index:02}"
        path = root / (stem + ".step")
        body = reopen(source)
        for i, kind in edits:
            body = mutate(body, points[i], kind, t)
        body, digest = write_step(path, body)
        views = sections(root, stem, body, t, width)
        gauges = inspect(body, points)
        delta = compare(path, source)
        result["cases"].append(
            {
                "stem": stem,
                "split": "initial" if index < first_transfer else "transfer",
                "sha256": digest,
                "edits": [[i, kind] for i, kind in edits],
                "views": views,
                "gauges": gauges,
                "delta": delta,
            }
        )
    return result


if __name__ == "__main__":
    root = Path("/work")
    (root / "pilot.json").write_bytes(
        attachment.encode(study(root, loads(sys.argv[1])))
    )
