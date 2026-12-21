"""Reviewed design envelopes and reference feature builders. Dimensions in mm."""

from math import cos, pi, sin

CATALOG = {
    "housing": {
        "purpose": "Locate a bearing outer ring against a shoulder and register on a mounting plate",
        "frame": "Origin at mounting face center; +Z toward bearing entry; first bolt on +X",
        "process": "Turn the register, bore and face groove; index drill and counterbore from +Z",
        "material": "Aluminum alloy",
        "context": "Check bearing fit, retention, seal compression and fastener selection separately",
        "ranges": {"seat": [40, 44, 48], "depth": [14, 17, 20], "pcd": [84, 90, 96]},
        "constants": {
            "flange_thickness": 12,
            "pilot_length": 3,
            "bolt_count": 6,
            "clearance_diameter": 6.6,
            "counterbore_diameter": 11,
            "counterbore_depth": 7,
            "groove_width": 3,
            "groove_depth": 2,
            "entry_chamfer": 1,
        },
        "handles": 7,
    },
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


def housing(seat, depth, pcd):
    r, pitch = seat / 2, pcd / 2
    outer, hub, pilot = pitch + 11, r + 6, r + 4
    top = 6 + depth
    tree = [
        feature("flange", "add", ["z", 0, 0, 0, 12, outer], "pcd"),
        feature("pilot", "add", ["z", 0, 0, -3, 3, pilot], "seat"),
        feature("hub", "add", ["z", 0, 0, 12, top - 12, hub], "seat", "depth"),
        feature("passage", "cut", ["z", 0, 0, -4, top + 5, r - 4], "seat", "depth"),
        feature("seat", "cut", ["z", 0, 0, 6, depth + 1, r], "seat", "depth"),
        feature(
            "lead",
            "cut",
            ["frustum", 0, 0, top - 1, 0, 0, 2, r, r + 2],
            "seat",
            "depth",
        ),
        feature("groove", "cut", ["ring_z", 0, 0, -1, 3, r + 7, r + 10], "seat"),
    ]
    regions = []

    def wall(name, role, radius, z0, z1, x=0, y=0):
        regions.append(
            surface(
                name,
                role,
                "Cylinder",
                [x, y, (z0 + z1) / 2],
                2 * pi * radius * (z1 - z0),
                radius=radius,
            )
        )

    def land(name, role, rin, rout, z, x=0, y=0):
        regions.append(surface(name, role, "Plane", [x, y, z], pi * (rout**2 - rin**2)))

    wall("flange", "rim", outer, 0, 12)
    wall("pilot", "register", pilot, -3, 0)
    wall("hub", "outside", hub, 12, top)
    wall("passage", "shaft clearance", r - 4, -3, 6)
    wall("seat", "bearing fit", r, 6, top - 1)
    land("seat", "shoulder", r - 4, r, 6)
    land("lead", "entry face", r + 1, hub, top)
    wall("groove", "inner", r + 7, 0, 2)
    wall("groove", "outer", r + 10, 0, 2)
    land("groove", "floor", r + 7, r + 10, 2)
    land("flange", "inner contact", pilot, r + 7, 0)
    regions.append(
        surface(
            "flange",
            "outer contact",
            "Plane",
            [0, 0, 0],
            pi * (outer**2 - (r + 10) ** 2 - 6 * 3.3**2),
        )
    )
    for i in range(6):
        x, y = (round(pitch * f(i * pi / 3), 10) for f in (cos, sin))
        hole, pocket = f"bolt_{i}", f"recess_{i}"
        tree.extend(
            [
                feature(hole, "cut", ["z", x, y, -1, 14, 3.3], "pcd"),
                feature(pocket, "cut", ["z", x, y, 5, 8, 5.5], "pcd"),
            ]
        )
        wall(hole, "clearance", 3.3, 0, 5, x, y)
        wall(pocket, "head clearance", 5.5, 5, 12, x, y)
        land(pocket, "head seat", 3.3, 5.5, 5, x, y)
    volume = pi * (
        12 * outer**2
        + 3 * pilot**2
        + (top - 12) * hub**2
        - 9 * (r - 4) ** 2
        - depth * r**2
        - r
        - 1 / 3
        - 2 * ((r + 10) ** 2 - (r + 7) ** 2)
        - 6 * (5 * 3.3**2 + 7 * 5.5**2)
    )
    return (
        tree,
        regions,
        volume,
        {
            "pilot_land_mm": (r + 7 - pilot, 3),
            "hub_to_recess_mm": (pitch - 5.5 - hub, 6),
            "groove_to_hole_mm": (pitch - 3.3 - r - 10, 4),
        },
    )


BUILDERS = {"bushing": bushing, "clevis": clevis, "sink": sink, "housing": housing}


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
