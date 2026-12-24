"""Independent scale-screen gates. Never use submitted region gauges as the oracle."""

import math

from data_gen.cad import attachment, critic, product
from data_gen.program import number
from data_gen.strict import loads

from . import autodrive_audit, autodrive_checks, motion_checks, vehicle_checks
from .vehicle_checks import require

EPS = 1e-5


def housing(folder, report, journal, bolts, *, distinguish_reliefs=False):
    members = report["members"]
    require(set(members) == {"housing", "sleeve"}, "cartridge parts")
    sleeve = members["sleeve"]
    outer = journal + 3
    bore = outer + 0.2
    bounds = members["housing"]["bounds"]
    require(
        max(abs(bounds[j]) for j in (0, 1, 3, 4)) <= 48 + EPS
        and math.dist(bounds[2::3], [-16, 16]) < EPS,
        "housing envelope",
    )
    require(members["housing"]["volume_mm3"] < 92000, "housing volume")
    require(
        math.dist(sleeve["bounds"], [-outer, -outer, -18, outer, outer, 18]) < EPS
        and abs(sleeve["volume_mm3"] - math.pi * 36 * (outer**2 - journal**2)) < EPS
        and sleeve["faces"] == 4,
        "plain sleeve",
    )
    require(
        len(report["assembly"]["pairs"]) == 1
        and abs(report["assembly"]["pairs"][0]["distance_mm"] - 0.2) < EPS,
        "radial fit",
    )
    gauges = [{"shape": ["ring_z", 0, 0, -16, 32, bore, bore + 4]}]
    holes = []
    for j in range(bolts):
        angle = math.tau * j / bolts
        x, y = 38 * math.cos(angle), 38 * math.sin(angle)
        holes.append((x, y, 3.5, -16, -8))
        gauges.extend(
            [
                {"shape": ["ring_z", x, y, -16, 8, 3.5, 7.5]},
                {
                    "shape": ["z", x, y, -8, 24, 7.5],
                    "void_bounds": [-48, -48, -16, 48, 48, 16],
                },
            ]
        )
    for name, checks, targets in [
        ("housing", gauges, [(0, 0, bore, -16, 16), *holes]),
        (
            "sleeve",
            [{"shape": ["ring_z", 0, 0, -18, 36, journal, outer]}],
            [(0, 0, journal, -18, 18)],
        ),
    ]:
        raw = critic._artifact(folder, name + "/model.step")
        require(
            attachment.digest(raw) == members[name]["step_sha256"], "changed cartridge"
        )
        result = motion_checks.inspect(raw, checks)
        require(
            all(
                g["capacity_mm3"] > 0 and g["violation_mm3"] == 0
                for g in result["regions"]
            ),
            "stock or tool access",
        )
        walls = [w for w in result["walls"] if w["inward"] and w["axis"] == "z"]
        if distinguish_reliefs and name == "housing":
            # Diagnostic only: permit additional apertures of a different
            # radius, never extra fastener bores. Retain all stock gauges.
            walls = [
                w
                for w in walls
                if min(abs(w["radius_mm"] - r) for r in (3.5, bore)) < EPS
            ]
        require(len(walls) == len(targets), "bore count")
        for x, y, r, z, top in targets:
            require(
                sum(
                    abs(w["radius_mm"] - r) < EPS
                    and math.dist(w["rims_mm"][0], [x, y, z]) < EPS
                    and math.dist(w["rims_mm"][1], [x, y, top]) < EPS
                    for w in walls
                )
                == 1,
                "bore registration",
            )
    return {
        "housing_mm3": members["housing"]["volume_mm3"],
        "bolts": bolts,
        "gap_mm": report["assembly"]["pairs"][0]["distance_mm"],
    }


def drive(folder, pitch, product_id, report):
    audit = autodrive_checks.check(folder, pitch)
    details = autodrive_audit.inspect(
        folder, pitch, {"product_id": product_id, **audit}
    )
    failures = audit["failures"]
    gaps = [j["nominal_gap_mm"] for j in report["motion"]["journals"]]
    if not all(0.19 - EPS <= gap <= 0.21 + EPS for gap in gaps):
        failures.append("tolerance headroom")
    for name, section in details["sections"].items():
        if (
            section["area_mm2"] < 12 - EPS
            or section["in_plane_bending_i_mm4"] < 9 - EPS
        ):
            failures.append(name + " section")
    return {
        **details,
        "failures": failures,
        "gaps_mm": gaps,
        "moving_mm3": audit["moving_mm3"],
    }


def measure(folder, family, dims, product_id):
    report = loads(critic._artifact(folder, "product.json"))
    require(not report.get("frames"), "world coordinates")
    if family == "drive":
        return drive(folder, dims["pitch"], product_id, report)
    if family in ("bellcrank", "caliper"):
        return motion_checks.check(
            folder,
            family,
            dims.get("reach", dims.get("travel")),
            offset=dims.get("offset", 40),
        )
    require("motion" not in report, "static product")
    if family == "panel":
        return vehicle_checks.panel(folder, dims["ribs"], dims["span"])
    if family == "rotor":
        require(set(report["members"]) == {"rotor"}, "rotor member")
        audit = vehicle_checks.rotor(folder, dims["vanes"])
        require(max(row[0] for row in audit["tracks_mm"]) <= 103.5 + EPS, "pad margin")
        return audit
    if family != "housing":
        raise ValueError("unexpected family")
    return housing(folder, report, **dims)


def validate(recipe, family, nominal, changes, *, derived_study=False):
    require(
        all(recipe["dimensions"][k] == v for k, v in nominal.items()),
        "nominal dimensions",
    )
    require(not any("installation" in p for p in recipe["parts"]), "world coordinates")
    if family == "drive":
        require(
            recipe["motion"]["kind"] == "fourbar" and len(recipe["parts"]) == 8,
            "cassette members",
        )
    # Preserve the original scalar-only contract for scale/1 replay, even
    # after the general compiler gains derived dimensions.
    if not derived_study:
        for value in recipe["dimensions"].values():
            number(value)
    product.expand(recipe, changes)
