"""Independent, world-coordinate requirements for the synthetic motion briefs."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic
from data_gen.isolation import ENV, kernel
from data_gen.strict import key, loads

EPS = 1e-5


def inspect(raw, gauges):
    request = {"sha256": attachment.digest(raw), "gauges": gauges}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "member.step").write_bytes(raw)
        subprocess.run(
            kernel(root, "cad.interface_worker", attachment.encode(request).decode()),
            env=ENV,
            check=True,
            timeout=40,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        report = loads(critic._artifact(root, "interfaces.json"))
    if report["request_id"] != key(request) or len(report["regions"]) != len(gauges):
        raise ValueError("unbound interfaces")
    return report


def through(walls, x, y, r, h):
    return (
        sum(
            w["inward"]
            and w["axis"] == "z"
            and abs(w["radius_mm"] - r) < EPS
            and all(
                math.dist(p, [x, y, z]) < EPS
                for p, z in zip(w["rims_mm"], [-h / 2, h / 2], strict=True)
            )
            for w in walls
        )
        == 1
    )


def check(folder, name, value, *, offset=40):
    if name not in ("bellcrank", "caliper"):
        raise ValueError("unexpected motion study")
    data = loads(critic._artifact(folder, "product.json"))
    arm = name == "bellcrank"
    member = "arm" if arm else "bridge"
    pins = {"pin": 0} if arm else {"lower_pin": -offset, "upper_pin": offset}
    h = 10 if arm else 16
    radius = 4 if arm else 5
    links = [(value, 0, 3), (0, 36, 3)] if arm else [(32, -29, 3.5), (32, 29, 3.5)]
    if set(data["members"]) != {member, *pins} or data.get("frames"):
        raise ValueError("expected specified world members")
    motion = data["motion"]
    contract = motion["contract"]
    output = contract["output"]
    failures = []

    def require(ok, label):
        if not ok:
            failures.append(label)

    require(
        contract["moving"] == [member]
        and contract["minimum_mm"] >= 0.1
        and motion["summary"]["lower_bound_mm"] >= 0.1,
        "moving group or clearance",
    )
    plans = contract["plans"]
    if len(plans) != 2 or len(motion["limits"]) != 2:
        raise ValueError("expected two signed limits")
    for sign, plan in zip((-1, 1), plans, strict=True):
        if arm:
            require(
                plan.get("start_deg") == 20 * sign
                and plan.get("axis") == [0, 0, 1]
                and plan.get("pivot_mm") == [0, 0, 0],
                "rotation",
            )
        else:
            require(plan.get("start_mm") == [0, 0, value * sign], "translation")
    if not output:
        raise ValueError("missing output")
    require(
        output["part"] == member
        and output["direction"] == ([0, 1, 0] if arm else [0, 0, 1])
        and output["tolerance_mm"] <= 0.001,
        "output contract",
    )
    x, y, z = data["assembly"]["vertex_mm"]
    require(abs(abs(z) - h / 2) < EPS and (not arm or x >= value - 12), "output corner")
    for sign, limit in zip((-1, 1), motion["limits"], strict=True):
        theta = math.radians(20 * sign)
        target = (
            [
                x * math.cos(theta) - y * math.sin(theta),
                x * math.sin(theta) + y * math.cos(theta),
                z,
            ]
            if arm
            else [x, y, z + value * sign]
        )
        require(
            math.dist(limit["vertex_mm"], target) < EPS
            and (not arm or abs(target[1] - y) > 18),
            "signed travel",
        )
    require(len(motion["journals"]) == len(pins), "journal count")
    for tag, at in pins.items():
        length = 18 if arm else 60
        facts = data["members"][tag]
        require(
            math.dist(
                facts["bounds"],
                [-radius, at - radius, -length / 2, radius, at + radius, length / 2],
            )
            < EPS
            and abs(facts["volume_mm3"] - math.pi * length * radius**2) < EPS,
            "pin geometry",
        )
        valid = []
        for spec, result in zip(contract["journals"], motion["journals"], strict=True):
            if spec["shaft"] != tag or spec["bearing"] != member:
                continue
            valid.append(
                spec["axis"] == "z"
                and math.dist(spec["station_mm"], [0, at, 0]) < EPS
                and spec["radial_gap_mm"] == [0.12, 0.28]
                and spec["datum_tolerance_mm"] <= 0.001
                and spec["minimum_engagement_mm"] >= h - 0.5
                and spec["axial_float_mm"] >= 0.25
                and min(
                    spec[k]
                    for k in (
                        "shaft_radius_error_mm",
                        "bore_radius_error_mm",
                        "relative_offset_mm",
                    )
                )
                >= 0.02
                and result["status"] == "pass"
                and abs(result["nominal_gap_mm"] - 0.2) < EPS
            )
        require(valid == [True], "journal tolerance")
    gauges = [{"shape": ["ring_z", a, b, -h / 2, h, r, r + 4]} for a, b, r in links]
    if not arm:
        gauges.append(
            {
                "shape": ["box", 18, -16, -8, 28, 32, 16],
                "void_bounds": [-14, -54, -8, 46, 54, 8],
            }
        )
    raw = critic._artifact(folder, f"{member}/model.step")
    if attachment.digest(raw) != data["members"][member]["step_sha256"]:
        raise ValueError("changed moving member")
    graph = attachment.extract(raw)[1]["brep"]
    # The largest-perimeter straight wire alone need not be the exterior
    # of a perforated plate. Require all other wires to be circular holes.
    caps = [
        f
        for f in graph["faces"]
        if f["surface"] == "Plane"
        and abs(f["centroid_mm"][2] - z) < EPS
        and abs(f["normal"][2]) > 1 - EPS
    ]
    outlines = [
        loop
        for f in caps
        for loop in f["loops"]
        if len(loop) >= 5 and all(graph["edges"][i]["curve"] == "Line" for i in loop)
    ]
    require(
        len(caps) == 1
        and len(outlines) == 1
        and all(
            loop == outlines[0]
            or (len(loop) == 1 and graph["edges"][loop[0]]["curve"] == "Circle")
            for loop in caps[0]["loops"]
        )
        and any(
            math.dist(graph["vertices_mm"][j], [x, y, z]) < EPS
            for i in outlines[0]
            for j in graph["edges"][i]["vertices"]
        ),
        "shaped outline and exterior corner",
    )
    measures = inspect(raw, gauges)
    facts = measures["facts"]
    low, high = ([-15, -15], [value + 12, 48]) if arm else ([-14, -54], [46, 54])
    bounds = facts["bounds"]
    require(
        all(
            low[i] - EPS <= bounds[i] and bounds[i + 3] <= high[i] + EPS
            for i in range(2)
        )
        and abs(bounds[2] + h / 2) < EPS
        and abs(bounds[5] - h / 2) < EPS,
        "envelope",
    )
    require(facts["volume_mm3"] < (30000 if arm else 70000), "volume")
    for a, b, r in [*links, *[(0, v, radius + 0.2) for v in pins.values()]]:
        require(through(measures["walls"], a, b, r, h), "missing through wall")
    for i, row in enumerate(measures["regions"]):
        volume = (
            math.pi * h * ((links[i][2] + 4) ** 2 - links[i][2] ** 2)
            if i < 2
            else 28 * 32 * 16
        )
        require(
            abs(row["capacity_mm3"] - volume) < EPS and row["violation_mm3"] == 0,
            "annular stock" if i < 2 else "blocked service window",
        )
    return {
        "status": "rejected" if failures else "pass",
        "failures": failures,
        "volume_mm3": facts["volume_mm3"],
        "interfaces": measures,
        "motion": motion["summary"],
    }
