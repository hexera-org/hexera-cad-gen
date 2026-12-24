"""Loose-state geometric comparison of two model-proposed rail architectures."""

from concurrent.futures import ThreadPoolExecutor
from itertools import product

from data_gen import ledger
from data_gen.cad import fit
from data_gen.strict import key

from . import mount_checks, rail_checks
from . import mount_geometry as geometry


def _roller(root, name, x, y, z):
    # Fixed axle, free outer surface; contact and bearing loads are not simulated.
    program = [
        geometry._feature("rim", ["z", x, y, z, 6, 4]),
        geometry._feature("axle", ["z", x, y, z - 1, 8, 1.5], "cut"),
    ]
    private = {
        "regions": [{"id": "bore", "expect": "void", "shape": ["z", x, y, z, 6, 1.5]}]
    }
    return geometry._build(
        root, name, [x - 4, y - 4, z, x + 4, y + 4, z + 6], program, private
    )[0]


def fixed_parts(root, data):
    bodies = {}
    volume = targets = 0
    for i, (size, cuts, center) in enumerate(rail_checks.supports(data)):
        name = f"rail{i}"
        bodies[name], amount, count = geometry.stock(
            root,
            name,
            list(map(float, size)),
            [list(map(float, row)) for row in cuts],
            0,
            center_y=float(center),
        )
        volume += amount
        targets += count
    _, _, outer, t = data["rails"]
    guides = {}
    if "strip" in data:
        span, w, h, bolt = data["strip"]
        for i, sign in enumerate((-1, 1)):
            name = f"strip{i}"
            guides[name], amount, count = geometry.stock(
                root,
                name,
                [span, w, h],
                [[x, 0, 1.5] for x in (-bolt, bolt)],
                t,
                center_y=sign * (outer - w / 2),
            )
            volume += amount
            targets += count
    else:
        for i, (x, y) in enumerate(sorted(mount_checks.corners(*data["roller"]))):
            name = f"roller{i}"
            guides[name] = _roller(root, name, x, y, t)
    return bodies, guides, volume, targets


def evaluate(root, data, kind, *, wide=False):
    issues = rail_checks.inspect(data, kind, wide=wide)
    if issues:
        return {"status": "rejected", "issues": issues}
    root.mkdir(mode=0o700)
    design = rail_checks.drawing(data)
    rails, guides, volume, targets = fixed_parts(root, data)
    result = geometry.motion(
        root, rail_checks.BRIEF, design, {**rails, **guides}, volume, targets
    )
    paths = result.pop("paths")
    studs = {f"stud{i}": (root / f"stud{i}/model.step").read_bytes() for i in range(4)}
    # Both guide hardware and studs seat on rails intentionally. Check their
    # mutual clearances separately; the linear travel checks do not see them.
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {
            f"{a}-{b}": pool.submit(
                fit.check_bytes, guides[a], studs[b], geometry.MINIMUM
            )
            for a, b in product(guides, studs)
        }
        fixed = {name: job.result() for name, job in jobs.items()}
    stress = geometry.stress(
        rail_checks.BRIEF,
        design,
        shift=0.5 if wide else 0.25,
        guide_radius=3.1,
        slot_limit=3.6 if wide else 3.5,
    )
    evidence = {"paths": paths, "fixed": fixed, "stress": stress}
    ledger.durable(root / "motion.json", evidence)
    passed = (
        result["passed"]
        and all(v["status"] == "clear" for v in fixed.values())
        and len(stress) == 8
        and all(s["clear"] and not s["issues"] for s in stress)
    )
    return {
        "status": "clear" if passed else "rejected",
        **rail_checks.stock_cost(data),
        "plate_volume_mm3": result["plate_volume_mm3"],
        "cutter_targets": result["cutter_targets"],
        "adjustment": sum(n.startswith("adjust") for n in paths),
        "service": sum(n.startswith("lift") for n in paths),
        "fixed_checks": len(fixed),
        "shifted_paths": sum(len(s["paths"]) for s in stress),
        "min_guide_mm": min(s["guide_clearance_mm"] for s in stress),
        "min_web_mm": round(min(s["slide_ligament_mm"] for s in stress), 9),
        "evidence_id": key(evidence),
    }
