"""Sandbox: construct bounded helical B-spline surfaces and round-trip STEP."""

import math
import sys
from pathlib import Path

import gmsh

from ..inspect import import_step
from ..program import primitive
from ..recheck import stable_step
from ..strict import key, loads
from . import attachment, thread


def arc(a, b, r, s):
    """Cubic Hermite approximation of a polar arc with linear radius."""
    u, v = complex(math.cos(a), math.sin(a)), complex(math.cos(b), math.sin(b))
    return (
        u * r,
        u * (r + (s - r + 1j * r * (b - a)) / 3),
        v * (s - (s - r + 1j * s * (b - a)) / 3),
        v * s,
    )


def thread_body(pair, z0, height, clearance):
    occ = gmsh.model.occ
    original = set(occ.getEntities())
    faces = []
    caps = [[], []]
    turns = height / pair.pitch
    n = math.ceil(turns * 16)
    # Each station has the same noncircular section, rotated as a function
    # of height. The z coordinate of the tensor surface is exactly affine.
    rails = []
    for j in range(n):
        a, b = (
            pair.hand * math.tau * (z0 / pair.pitch + turns * k / n) for k in (j, j + 1)
        )
        for k, rot in enumerate(arc(a, b, 1, 1)):
            if j and k == 0:
                continue
            rails.append((z0 + height * (j + k / 3) / n, rot))
    for side in range(4):
        controls = []
        for j in range(4):
            a, b = ((4 * side + k - 2) / 16 for k in (j, j + 1))
            segment = arc(
                a * math.tau,
                b * math.tau,
                pair.radius(a) + clearance,
                pair.radius(b) + clearance,
            )
            controls.extend(segment[1:] if j else segment)
        net = [
            [occ.addPoint((p * rot).real, (p * rot).imag, z) for p in controls]
            for z, rot in rails
        ]
        mult = [4, 3, 3, 3, 4]
        faces.append(
            occ.addBSplineSurface(
                [p for row in net for p in row],
                len(controls),
                degreeU=3,
                degreeV=3,
                knotsU=list(range(5)),
                multiplicitiesU=mult,
                knotsV=list(range(n + 1)),
                multiplicitiesV=[4] + [3] * (n - 1) + [4],
            )
        )
        for end in (0, -1):
            caps[end].append(
                occ.addBSpline(
                    net[end], degree=3, knots=list(range(5)), multiplicities=mult
                )
            )
    for edges in caps:
        faces.append(occ.addPlaneSurface([occ.addWire(edges, checkClosed=True)]))
    temporary = set(occ.getEntities()) - original
    solid = (3, occ.addVolume([occ.addSurfaceLoop(faces, sewing=True)]))
    occ.remove(sorted(temporary, reverse=True), recursive=True)
    return [solid]


def build(pair, kind):
    occ = gmsh.model.occ
    corner = pair.flats / math.sqrt(3)
    if kind == "bolt":
        threaded = thread_body(pair, 0, pair.thread_end, 0)
        plain = primitive(
            ["z", 0, 0, pair.thread_end, pair.length - pair.thread_end, pair.shank]
        )
        head = primitive(["prism", 0, 0, pair.length, corner, pair.head, 6, 0])
        result, _ = occ.fuse(plain, head + threaded)
    elif kind == "nut":
        cutter = thread_body(pair, pair.projection, pair.nut, pair.relief)
        blank = primitive(["prism", 0, 0, pair.projection, corner, pair.nut, 6, 0])
        result, _ = occ.cut(blank, cutter)
    else:
        raise ValueError("unknown thread member")
    occ.synchronize()
    if len(result) != 1 or result[0][0] != 3 or occ.getMass(*result[0]) <= 0:
        raise ValueError("invalid threaded solid")


def run(root, request):
    pair = thread.Pair(**request["dimensions"])
    gmsh.initialize(["thread"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    results = {}
    for kind in ("bolt", "nut"):
        gmsh.clear()
        build(pair, kind)
        path = root / (kind + ".step")
        gmsh.write(str(path))
        raw = stable_step(path.read_bytes())
        path.write_bytes(raw)
        facts = import_step(path)
        results[kind] = {"sha256": attachment.digest(raw), "facts": facts}
    assemblies = {}
    for name, travel in [
        ("installed", 0),
        ("partial", pair.projection + pair.pitch / 4),
        ("free", pair.projection + pair.nut + pair.pitch),
    ]:
        gmsh.clear()
        occ = gmsh.model.occ
        occ.importShapes(str(root / "bolt.step"), format="step")
        nut = occ.importShapes(str(root / "nut.step"), format="step")
        pose = pair.pose(travel)
        if travel:
            occ.rotate(nut, 0, 0, 0, 0, 0, 1, math.radians(pose["angle_deg"]))
            occ.translate(nut, 0, 0, pose["dz_mm"])
        occ.synchronize()
        path = root / (name + ".step")
        gmsh.write(str(path))
        raw = stable_step(path.read_bytes())
        path.write_bytes(raw)
        assemblies[name] = {
            "sha256": attachment.digest(raw),
            "travel_mm": travel,
            "pose": pose,
        }
    return {"request_id": key(request), "members": results, "assemblies": assemblies}


if __name__ == "__main__":
    root = Path("/work")
    (root / "result.json").write_bytes(attachment.encode(run(root, loads(sys.argv[1]))))
