"""Reviewed design envelopes and reference feature builders. Dimensions in mm."""

from math import pi

CATALOG = {
    "bushing": {
        "purpose": "Guide a rotating shaft and seat axially against a housing shoulder",
        "frame": "Origin at shaft center on housing shoulder; +Z toward flange",
        "process": "Turn and bore from round bar",
        "material": "Bearing bronze",
        "context": "Sliding journal; check lubrication, shaft fit and housing fit",
        "ranges": {"bore": [12, 16, 20], "length": [20, 28, 40], "flange": [3, 4, 6]},
        "constants": {"body_diameter": 26, "flange_diameter": 36},
        "handles": 1,
    },
    "clevis": {
        "purpose": "Connect a linkage tongue to a bolted base through a transverse pin",
        "frame": "Origin at mounting footprint center; +Z toward ears; pin along X",
        "process": "Mill slot from billet and line drill both ears in one setup",
        "material": "Low carbon steel",
        "context": "Pivoting linkage; check pin bearing, tongue clearance and base fasteners",
        "ranges": {"gap": [14, 18, 22], "ear": [6, 8, 10], "pin": [8, 10, 12]},
        "constants": {"base_thickness": 10, "pin_height": 34, "mount_pitch": 62},
        "handles": 4,
    },
    "sink": {
        "purpose": "Spread heat from a flat module into parallel air channels",
        "frame": "Origin at module contact center; +Z toward tips; channels along Y",
        "process": "Extrude along Y, cut to length and finish the module face",
        "material": "Aluminum alloy",
        "context": "Electronics cooling; airflow and module interface unspecified",
        "ranges": {"fins": [6, 8, 10], "height": [14, 20, 26], "base": [4, 5, 8]},
        "constants": {"width": 80, "depth": 60, "fin_thickness": 2},
        "handles": 0,
    },
}


def defaults(family):
    return {k: v[1] for k, v in CATALOG[family]["ranges"].items()}


def validate(family, p):
    if not isinstance(family, str) or family not in CATALOG:
        raise ValueError("unknown_family")
    ranges = CATALOG[family]["ranges"]
    if type(p) is not dict or p.keys() != ranges.keys():
        raise ValueError("parameter_set")
    for k, (lo, _, hi) in ranges.items():
        if type(p[k]) is not int or not lo <= p[k] <= hi:
            raise ValueError("range_" + k)


def feature(name, op, shape, *depends):
    return {"id": name, "op": op, "shape": shape, "depends_on": list(depends)}


def surface(feature_id, role, kind, center, area, axis="z", radius=None):
    return {
        "feature": feature_id,
        "role": role,
        "type": kind,
        "center_mm": center,
        "area_mm2": area,
        "axis": axis,
        "radius_mm": radius,
    }


def bushing(bore, length, flange):
    r = bore / 2
    tree = [
        feature("sleeve", "add", ["z", 0, 0, -length, length, 13], "length"),
        feature("collar", "add", ["z", 0, 0, 0, flange, 18], "flange"),
        feature(
            "journal",
            "cut",
            ["z", 0, 0, -length - 1, length + flange + 2, r],
            "bore",
            "length",
            "flange",
        ),
    ]
    regions = [
        surface(
            "journal",
            "shaft sliding surface",
            "Cylinder",
            [0, 0, (flange - length) / 2],
            pi * bore * (length + flange),
            radius=r,
        ),
        surface(
            "sleeve",
            "housing register",
            "Cylinder",
            [0, 0, -length / 2],
            26 * pi * length,
            radius=13,
        ),
        surface("collar", "axial shoulder", "Plane", [0, 0, 0], pi * (18**2 - 13**2)),
    ]
    volume = pi * ((169 - r * r) * length + (324 - r * r) * flange)
    return tree, regions, volume, {"radial_wall_mm": (13 - r, 3)}


def clevis(gap, ear, pin):
    tree = [feature("foot", "add", ["box", -42, -16, 0, 84, 32, 10])]
    regions = [
        surface("foot", "frame contact", "Plane", [0, 0, 0], 84 * 32 - 2 * pi * 4**2)
    ]
    for name, s in [("left", -1), ("right", 1)]:
        x = s * (gap + ear) / 2
        tree.extend(
            [
                feature(
                    name + "_lug",
                    "add",
                    ["box", x - ear / 2, -12, 10, ear, 24, 24],
                    "gap",
                    "ear",
                ),
                feature(
                    name + "_crown",
                    "add",
                    ["x", x - ear / 2, 0, 34, ear, 12],
                    "gap",
                    "ear",
                ),
                feature(name + "_mount", "cut", ["z", 31 * s, 0, -1, 12, 4]),
            ]
        )
        regions.extend(
            [
                surface(
                    name + "_mount",
                    "fastener clearance",
                    "Cylinder",
                    [31 * s, 0, 5],
                    80 * pi,
                    radius=4,
                ),
                surface(
                    "pivot",
                    name + " pin bearing",
                    "Cylinder",
                    [x, 0, 34],
                    pi * pin * ear,
                    "x",
                    pin / 2,
                ),
            ]
        )
    tree.append(feature("pivot", "cut", ["x", -43, 0, 34, 86, pin / 2], "pin"))
    volume = (84 * 32 - 32 * pi) * 10 + 2 * ear * (
        24**2 + 72 * pi - pi * (pin / 2) ** 2
    )
    return (
        tree,
        regions,
        volume,
        {"crown_wall_mm": (12 - pin / 2, 6), "bolt_to_lug_mm": (27 - gap / 2 - ear, 6)},
    )


def sink(fins, height, base):
    tree = [feature("spreader", "add", ["box", -40, -30, 0, 80, 60, base], "base")]
    regions = [surface("spreader", "module contact", "Plane", [0, 0, 0], 4800)]
    pitch = 80 / fins
    for i in range(fins):
        x = (i + 0.5) * pitch - 40
        name = f"fin_{i}"
        tree.append(
            feature(
                name,
                "add",
                ["box", x - 1, -30, base, 2, 60, height],
                "base",
                "height",
                "fins",
            )
        )
        for side in (-1, 1):
            role = "negative air flank" if side < 0 else "positive air flank"
            regions.append(
                surface(
                    name,
                    role,
                    "Plane",
                    [x + side, 0, base + height / 2],
                    height * 60,
                    "x",
                )
            )
    return (
        tree,
        regions,
        60 * (80 * base + 2 * fins * height),
        {"channel_width_mm": (pitch - 2, 6)},
    )


BUILDERS = {"bushing": bushing, "clevis": clevis, "sink": sink}


def design(family, p):
    validate(family, p)
    tree, regions, volume, checks = BUILDERS[family](**p)
    for name, (value, minimum) in checks.items():
        if value < minimum:
            raise ValueError(name)
    for region in regions:
        region["id"] = region["feature"] + ":" + region["role"].replace(" ", "_")
    return (
        tree,
        regions,
        volume,
        {k: {"value": v, "minimum": m} for k, (v, m) in checks.items()},
    )
