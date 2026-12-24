"""Contract checks on the submitted cassette, independent of its self-authored gauges."""

import math
from itertools import product

from data_gen.cad import attachment, critic, fourbar
from data_gen.strict import loads

from . import motion_checks

PLATES = ("base", "lever", "rod", "horn")
EPS = 1e-5


def envelope(metrics, role, box, pitch):
    """Cover the swept neutral box, padding each midpoint by speed times half width."""
    corners = [complex(x, y) for x, y in product(*zip(box[:2], box[3:5], strict=True))]
    i = fourbar.GROUPS.index(role)
    pivot = complex(*metrics["axes_mm"][(0, 0, 1, 3)[i]])
    speed = metrics["rates"][i] * max(abs(p - pivot) for p in corners)
    if role == "coupler":
        speed += metrics["lengths_mm"][0]
    low, high = metrics["limits_rad"]
    margins = [box[2] + 18, 18 - box[5]]
    width = (high - low) / 512
    for j in range(512):
        pose = fourbar.solve(metrics, low + (j + 0.5) * width)
        x, y, t = fourbar.transform(metrics, role, pose)
        rotation = complex(math.cos(t), math.sin(t))
        for corner in corners:
            p = complex(x, y) + rotation * corner
            margins.append(
                min(p.real + 30, pitch + 42 - p.real, p.imag + 62, 62 - p.imag)
                - speed * width / 2
            )
    return min(margins)


def proxy(gaps, lengths):
    # Independent, isolated joint diagnostics. Not a bound on the chain.
    return [
        4 * math.degrees(math.asin(sum(pair) / (2 * length)))
        for pair, length in zip(gaps, [lengths[0]] * 2 + [lengths[2]] * 2, strict=True)
    ]


def attachment_travel(record, pitch):
    """Track both actual bore rims, independently of the chosen corner."""
    motion = record["motion"]
    z, Z = record["members"]["horn"]["bounds"][2::3]
    results = []
    for pose, angle in zip(
        [record["assembly"], *motion["limits"]],
        [0, *motion["summary"]["output_deg"]],
        strict=True,
    ):
        theta = math.radians(angle)
        x, y = pitch + 20 * math.cos(theta), 20 * math.sin(theta)
        matches = [
            wall
            for wall in pose["walls"]["horn"]
            if wall["axis"] == "z"
            and wall["inward"]
            and abs(wall["radius_mm"] - 3) < EPS
            and all(
                math.dist(rim, [x, y, height]) < EPS
                for rim, height in zip(wall["rims_mm"], (z, Z), strict=True)
            )
        ]
        if len(matches) != 1:
            raise ValueError("missing or ambiguous output attachment")
        results.append(matches[0]["rims_mm"][0][:2])
    return results


def check(folder, pitch):
    r = loads(critic._artifact(folder, "product.json"))
    m = r["motion"]
    rule = m["contract"]
    groups = rule["groups"]
    roles = {name: role for role, items in groups.items() for name in items}
    members = r["members"]
    axes = m["metrics"]["axes_mm"]
    failures = []

    def require(ok, code):
        if not ok:
            failures.append(code)

    pins = [p["shaft"] for p in rule["pivots"]]
    if (
        len(set(pins)) != 4
        or set(pins) & set(PLATES)
        or set(members) != {*pins, *PLATES}
        or r["frames"]
        or rule["drive_pins"]
        or any(roles[p] != role for p, role in zip(PLATES, fourbar.GROUPS, strict=True))
    ):
        raise ValueError("member roles")
    require(
        math.dist(axes[0], [0, 0]) <= EPS and math.dist(axes[3], [pitch, 0]) <= EPS,
        "fixed_axes",
    )
    require(
        rule["limits_deg"] == [-25, 25]
        and rule["minimum_mm"] >= 0.1
        and rule["minimum_transmission_deg"] >= 45,
        "drive_limits",
    )
    require(
        rule["output"]["part"] == "horn"
        and rule["output"]["minimum_deg"] >= 22
        and rule["output"]["maximum_deg"] <= 29,
        "output_contract",
    )
    lo, hi = m["summary"]["output_deg"]
    require(-29 <= lo <= -22 and 22 <= hi <= 29, "signed_output")
    attachment_travel(r, pitch)
    for pose in [r["assembly"], *m["limits"]]:
        require(
            len(pose["pairs"]) == 28
            and min(row["distance_mm"] for row in pose["pairs"]) >= 0.1,
            "pair_clearance",
        )
    require(m["summary"]["lower_bound_mm"] >= 0.1, "sweep_clearance")
    margin = {
        k: envelope(m["metrics"], roles[k], v["bounds"], pitch)
        for k, v in members.items()
    }
    require(min(margin.values()) >= -EPS, "swept_envelope")
    holes = {
        "base": [(15, 0, 2.5), (pitch - 15, 0, 2.5)],
        "lever": [],
        "horn": [(pitch + 20, 0, 3)],
        "rod": [],
    }
    gaps = []
    for i, pivot in enumerate(rule["pivots"]):
        name = pins[i]
        pair = [PLATES[i], PLATES[(i + 1) % 4]]
        if sorted(b[0] for b in pivot["bearings"]) != sorted(pair):
            raise ValueError("incorrect shaft pairing")
        pin = members[name]
        a, b = pin["bounds"][2::3]
        lands = m["journals"][2 * i : 2 * i + 2]
        radius = lands[0]["shaft"]["radius_mm"]
        require(
            2.5 - EPS <= radius <= 4 + EPS
            and pin["faces"] == 3
            and abs(pin["volume_mm3"] - math.pi * radius**2 * (b - a)) < EPS,
            "plain_pin",
        )
        gaps.append([])
        for bearing, land in zip(pivot["bearings"], lands, strict=True):
            plate = bearing[0]
            z, Z = members[plate]["bounds"][2::3]
            require(z - a >= 0.5 - EPS and b - Z >= 0.5 - EPS, "pin_projection")
            require(
                land["minimum_overlap_mm"] >= 4 - EPS and bearing[2] >= 4, "engagement"
            )
            gap = land["nominal_gap_mm"]
            require(0.16 - EPS <= gap <= 0.24 + EPS, "radial_gap")
            gaps[-1].append(gap)
            holes[plate].append((*axes[i], land["bore"]["radius_mm"]))
    interfaces = {}
    for plate, targets in holes.items():
        z, Z = members[plate]["bounds"][2::3]
        raw = critic._artifact(folder, f"{plate}/model.step")
        if attachment.digest(raw) != members[plate]["step_sha256"]:
            raise ValueError("changed plate")
        gauges = [
            {"shape": ["ring_z", x, y, z, Z - z, radius, radius + 2]}
            for x, y, radius in targets
        ]
        measured = motion_checks.inspect(raw, gauges)
        # A plate must be prismatic across its full thickness. Disallow
        # hidden pockets, shoulders or partial-depth openings in the score.
        graph = attachment.extract(raw)[1]["brep"]
        for face in graph["faces"]:
            low, high = face["occ_bounds_mm"][2::3]
            cap = face["surface"] == "Plane" and any(
                max(abs(low - h), abs(high - h)) < EPS for h in (z, Z)
            )
            side = (
                abs(low - z) < EPS
                and abs(high - Z) < EPS
                and (
                    (face["surface"] == "Plane" and abs(face["normal"][2]) < EPS)
                    or (
                        face["surface"] == "Cylinder"
                        and abs(face["cylinder"]["axis"][2]) > 1 - EPS
                    )
                )
            )
            require(cap or side, "non_prismatic_" + plate)
        interfaces[plate] = measured
        for (x, y, radius), region in zip(targets, measured["regions"], strict=True):
            walls = [
                w
                for w in measured["walls"]
                if w["axis"] == "z"
                and w["inward"]
                and abs(w["radius_mm"] - radius) <= EPS
                and math.dist(w["rims_mm"][0], [x, y, z]) <= EPS
                and math.dist(w["rims_mm"][1], [x, y, Z]) <= EPS
            ]
            require(len(walls) == 1, "through_bore_" + plate)
            require(
                region["violation_mm3"] == 0
                and abs(region["capacity_mm3"] - math.pi * (4 * radius + 4) * (Z - z))
                < EPS,
                "stock_" + plate,
            )
    volume = math.fsum(
        v["volume_mm3"] for k, v in members.items() if roles[k] != "ground"
    )
    losses = proxy(gaps, m["metrics"]["lengths_mm"])
    return {
        "status": "rejected" if failures else "pass",
        "failures": sorted(set(failures)),
        "axes_mm": axes,
        "margins_mm": margin,
        "moving_mm3": volume,
        "joint_proxies_deg": losses,
        "score": volume + 10000 * sum(losses) if not failures else None,
        "motion": m["summary"],
        "interfaces": interfaces,
    }
