"""Compile mount drawings, reimport STEP and test relative motion. No HTTP."""

from concurrent.futures import ThreadPoolExecutor
from math import isclose, pi
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import fit, history, insertion, session
from data_gen.strict import key

from .mount_checks import corners, perturb, segment, sensitivity

GAP = 0.5  # Deliberately separate mating faces for loose-state path checking.
MINIMUM = 0.2


def _feature(name, shape, op="add"):
    return {"id": name, "shape": shape, "op": op}


def _build(root, name, bounds, program, private):
    task = {
        "schema": "data-gen/task/1",
        "public": {
            "brief": f"Mount pilot: {name} (mm), loose-state geometry only.",
            "parameters": {},
            "bounds": bounds,
        },
        "private": private,
    }
    assignments, spec = session.validate(task)
    folder = root / name
    folder.mkdir()
    result = session.evaluate(program, assignments, spec, folder, public=task["public"])
    if result["status"] != "passed_checks":
        raise ValueError(f"{name}: geometry not verified")
    path = folder / "model.step"
    record = history.recover(path, replay=True)["history"]
    if key(record["source"]["program"]) != key(program):
        raise ValueError("changed construction history")
    return path.read_bytes(), record["measured_step"]["volume_mm3"]


def plate(root, drawing, name, offset=0):
    z = 0 if name == "base" else drawing["base"][2] + GAP
    return stock(root, name, drawing[name], drawing[name + "_cuts"], z, offset)


def stock(root, name, size, cuts, z, offset=0, center_y=0):
    """Build a rectangular plate. XY cuts are in part-local coordinates."""
    length, width, t = size
    x, y = offset - length / 2, center_y - width / 2
    bounds = [x, y, z, x + length, y + width, z + t]
    program = [_feature("stock", ["box", x, y, z, length, width, t])]
    regions = []
    access = []
    area = length * width
    for i, cut in enumerate(cuts):
        left, right, v, r = segment(cut)
        area -= pi * r * r + 2 * r * (right - left)
        left += offset
        right += offset
        v += center_y
        if right > left:
            program.append(
                _feature(
                    f"slot{i}",
                    ["box", left, v - r, z - 1, right - left, 2 * r, t + 2],
                    "cut",
                )
            )
        for j, u in enumerate(dict.fromkeys((left, right))):
            tag = f"cut{i}_{j}"
            program.append(_feature(tag, ["z", u, v, z - 1, t + 2, r], "cut"))
            regions.append({"id": tag, "expect": "void", "shape": ["z", u, v, z, t, r]})
            access.append(
                {
                    "id": tag,
                    "from": ["zmax"],
                    "tip_mm": [u, v, z],
                    "cutter_radius_mm": 1.5,
                    "holder_radius_mm": 6,
                    "holder_clearance_mm": 0.25,
                    "stickout_mm": 12,
                }
            )
    private = {
        "regions": regions,
        "openings": {"zmin": len(cuts), "zmax": len(cuts)},
        "billet_milling": {"access": access, "max_directions": 1},
    }
    raw, volume = _build(root, name, bounds, program, private)
    if not isclose(volume, area * t, rel_tol=1e-8, abs_tol=1e-6):
        raise ValueError("STEP volume differs from drawing")
    return raw, volume, len(access)


def stud(root, drawing, i):
    x, y = drawing["studs"][i]
    base = drawing["base"][2]
    # Model only the part above its fixed base seat. No thread engagement.
    height = GAP + drawing["slide"][2] + GAP
    head = base + height
    program = [
        _feature("post", ["z", x, y, base, height + 1, 2.5]),
        _feature("head", ["z", x, y, head, 4, 6]),
    ]
    private = {
        "regions": [
            {
                "id": "core",
                "expect": "material",
                "shape": ["z", x, y, base, height + 4, 2.5],
            }
        ]
    }
    return _build(
        root, f"stud{i}", [x - 6, y - 6, base, x + 6, y + 6, head + 4], program, private
    )[0]


def motor(root, drawing, side, pitch, offset):
    top = drawing["base"][2] + GAP + drawing["slide"][2]
    z = top + GAP
    x = offset - side / 2
    bounds = [x, -side / 2, -8, x + side, side / 2, z + 36]
    program = [
        _feature("body", ["box", x, -side / 2, z, side, side, 36]),
        _feature("pilot", ["z", offset, 0, z - 4, 5, 11]),
        _feature("shaft", ["z", offset, 0, -8, z + 8, 5]),
    ]
    for i, (a, b) in enumerate(sorted(corners(pitch / 2, pitch / 2))):
        program.append(
            _feature(f"flange{i}", ["z", offset + a, b, z - 1, 38, 2], "cut")
        )
    private = {
        "regions": [
            {
                "id": "axis",
                "expect": "material",
                "shape": ["z", offset, 0, -8, z + 44, 5],
            }
        ]
    }
    return _build(root, f"motor{side}", bounds, program, private)[0]


def path(moving, stationary, start):
    endpoint = fit.check_bytes(moving, stationary, MINIMUM)
    plan = insertion.contract(("fixed", "moving"), ("moving", start))
    report, samples = insertion.check(moving, stationary, 0, plan, MINIMUM, endpoint)
    return {"endpoint": endpoint, "path": report, "start_mm": start, "samples": samples}


def stress(brief, drawing, *, shift=0.25, guide_radius=3, slot_limit=3.5):
    """Rebuild the perturbed STEP even when the analytic design rules fail."""
    travel = brief["travel"]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        studs = [stud(root, drawing, i) for i in range(4)]

        def check(item):
            index, row = item
            shifted = perturb(drawing, *row["shift_mm"])
            folder = root / str(index)
            folder.mkdir()
            moving = plate(folder, shifted, "slide", travel)[0]
            proofs = [path(moving, fixed, [-2 * travel, 0, 0]) for fixed in studs]
            return {
                **row,
                "paths": [p["path"] for p in proofs],
                "clear": all(
                    p["path"]["status"] == p["endpoint"]["status"] == "clear"
                    for p in proofs
                ),
            }

        cases = sensitivity(
            brief,
            drawing,
            shift=shift,
            guide_radius=guide_radius,
            slot_limit=slot_limit,
        )
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(check, enumerate(cases)))


def audit(root, brief, drawing):
    """Check every moving/fixed pair. Motor and slide translate as a group.

    Only relative motion affects interference. During adjustment the motor vs
    slide transform is constant, checked at the endpoint of the service path.
    The stud bases intentionally seat on the fixed base and are not moving.
    """
    base, base_volume, base_targets = plate(root, drawing, "base")
    fixed = {"base": base}
    return motion(root, brief, drawing, fixed, base_volume, base_targets)


def motion(root, brief, drawing, fixed, base_volume, base_targets):
    """The guide type changes the fixed obstacles, not the path rules."""
    travel = brief["travel"]
    fixed = dict(fixed)
    for i in range(4):
        fixed[f"stud{i}"] = stud(root, drawing, i)
    checks = {}
    with ThreadPoolExecutor(max_workers=4) as pool:

        def sweep(label, solid, obstacles, offset):
            for obstacle, body in obstacles.items():
                checks[f"{label}-{obstacle}"] = pool.submit(path, solid, body, offset)

        for position, offset in (("center", 0), ("left", -travel), ("right", travel)):
            folder = root / position
            folder.mkdir()
            slide, slide_volume, slide_targets = plate(folder, drawing, "slide", offset)
            if position == "right":
                sweep("adjust-slide", slide, fixed, [-2 * travel, 0, 0])
            for side, pitch in brief["motors"]:
                body = motor(folder, drawing, side, pitch, offset)
                if position == "right":
                    sweep(f"adjust-motor{side}", body, fixed, [-2 * travel, 0, 0])
                sweep(
                    f"lift-{position}-motor{side}",
                    body,
                    {**fixed, "slide": slide},
                    [0, 0, 40],
                )
        paths = {name: job.result() for name, job in checks.items()}
    return {
        "paths": paths,
        "cutter_targets": base_targets + slide_targets,
        "plate_volume_mm3": base_volume + slide_volume,
        "passed": all(
            row["endpoint"]["status"] == row["path"]["status"] == "clear"
            for row in paths.values()
        ),
    }
