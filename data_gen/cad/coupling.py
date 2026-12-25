"""Cross-pinned flanged shaft. mm, N, N mm, MPa. Not a hardware standard."""

import math

from ..program import number

FIELDS = (
    "hub",
    "height",
    "flange",
    "thick",
    "holes",
    "pin",
    "end",
    "head",
    "cap",
    "wire",
    "tail",
    "radial",
    "drill",
)


def validate(answer, shaft, pcd):
    if not isinstance(answer, dict) or set(answer) != set(FIELDS):
        raise ValueError("dimension fields")
    h, z, f, t, n, p, e, head, c, w, tail, r, g = (number(answer[k]) for k in FIELDS)
    if not (
        12 <= number(shaft) <= 18
        and 36 <= number(pcd) <= 50
        and shaft + 8 <= h <= pcd - 10
        and h == int(h)
        and 24 <= z <= 42
        and pcd + 10 <= f <= pcd + 16
        and 4 <= t <= 8
        and type(n) is int
        and 3 <= n <= 6
        and 4 <= p <= shaft / 2
        and p == int(p)
        and 6 <= e <= 16
        and p + 3 <= head <= p + 7
        and 2 <= c <= 5
        and 3 <= tail <= 6
        and all(2 * v == int(2 * v) for v in (z, f, t, e, head, c, tail))
        and w in (0.8, 1, 1.2, 1.5)
        and r in (0.04, 0.05, 0.06)
        and g in (0.04, 0.05, 0.06)
    ):
        raise ValueError("dimension domain")


def screen(answer, load, change=0):
    shaft, torque, axial, pcd = load
    validate(answer, shaft, pcd)
    if change not in (0, -2) or not (
        0 < number(torque) <= 50 and 0 < number(axial) <= 2000
    ):
        raise ValueError("load case")
    h, z, _, t, _, p, e, head, _, w, _, r, g = (answer[k] for k in FIELDS)
    wall = (h - shaft) / 2 - r
    stock = e - p / 2 - g
    access = z + change - e - max(head / 2, p / 2 + w / 2) - t
    backlash = 2 * math.degrees(math.asin(2 * (g + 0.025) / (shaft / 2 - 0.025)))
    force = 1.5 * math.hypot(torque * 1000 / (0.8 * shaft), axial / 2)
    d = p - 0.05
    bending = 32 * force * (h / 4) / (math.pi * d**3)
    shear = 4 * force / (math.pi * d**2)
    equivalent = math.hypot(bending, math.sqrt(3) * shear)
    bearing = force / (d * wall)
    torsion = 3 * 16 * 1.5 * torque * 1000 / (math.pi * shaft**3)
    failures = [
        name
        for name, ok in {
            "wall": wall >= 4,
            "end": stock >= 3.5,
            "access": access >= 2,
            "keeper": w <= p / 4,
            "fit": min(r, g) - 0.025 >= 0.01 and max(r, g) + 0.025 <= 0.09,
            "backlash": backlash <= 3.5,
            "pin": equivalent <= 240,
            "bearing": bearing <= 80,
            "shaft": torsion <= 100,
        }.items()
        if not ok
    ]
    return {
        "failures": failures,
        "pin_bending_mpa": bending,
        "pin_shear_mpa": shear,
        "pin_combined_mpa": equivalent,
        "shaft_shear_proxy_mpa": torsion,
        "bearing_mpa": bearing,
        "wall_mm": wall,
        "end_stock_mm": stock,
        "access_mm": access,
        "centered_play_deg": backlash,
        "shaft_clearance_mm": [r - 0.025, r + 0.025],
        "pin_clearance_mm": [g - 0.025, g + 0.025],
        "factored_per_side_n": force,
        "manufacturing_qualified": False,
    }


def recipe(answer, shaft, pcd, *, keeper_gap=0.5):
    validate(answer, shaft, pcd)
    if number(keeper_gap) not in (0.3, 0.5):
        raise ValueError("unsupported keeper stand-off")
    dimensions = {
        **answer,
        "shaft": shaft,
        "pcd": pcd,
        "z": "=height-end",
        "bore": "=shaft/2+radial",
        "cross": "=pin/2+drill",
        "left": "=-hub/2-0.25",
        "keeper": f"=hub/2+wire/2+{keeper_gap}",
        "right": "=keeper+tail",
        "bend": "=wire*1.5",
        "reach": "=pin/2+bend+wire/2+0.6",
    }

    def part(name, bounds, core, *steps):
        return {
            "name": name,
            "bounds": bounds,
            "regions": [{"id": "stock", "shape": core, "expect": "material"}],
            "program": [
                {
                    "op": op,
                    "id": tag,
                    "shape": shape,
                    **({"repeat": "$holes"} if tag == "bolt_circle" else {}),
                }
                for op, tag, shape in steps
            ],
        }

    drill = ("cut", "pin_bore", ["x", "=-hub", 0, "$z", "=2*hub", "$cross"])
    return {
        "dimensions": dimensions,
        "parts": [
            part(
                "shaft",
                ["=-shaft/2", "=-shaft/2", -20, "=shaft/2", "=shaft/2", "$height"],
                ["z", 0, 0, -15, 3, 2],
                ("add", "turned", ["z", 0, 0, -20, "=height+20", "=shaft/2"]),
                drill,
            ),
            part(
                "hub",
                ["=-flange/2", "=-flange/2", 0, "=flange/2", "=flange/2", "$height"],
                ["z", "=bore+1.5", 0, 1, 1, 1],
                ("add", "flange", ["z", 0, 0, 0, "$thick", "=flange/2"]),
                ("add", "barrel", ["z", 0, 0, "$thick", "=height-thick", "=hub/2"]),
                ("cut", "shaft_bore", ["z", 0, 0, -1, "=height+2", "$bore"]),
                drill,
                (
                    "cut",
                    "bolt_circle",
                    [
                        "z",
                        "=pcd/2*cos(360*idx/holes)",
                        "=pcd/2*sin(360*idx/holes)",
                        -1,
                        "=thick+2",
                        2.25,
                    ],
                ),
            ),
            part(
                "pin",
                [
                    "=left-cap",
                    "=-head/2",
                    "=z-head/2",
                    "$right",
                    "=head/2",
                    "=z+head/2",
                ],
                ["x", -1, 0, "$z", 2, 1],
                ("add", "stem", ["x", "$left", 0, "$z", "=right-left", "=pin/2"]),
                ("add", "head", ["x", "=left-cap", 0, "$z", "$cap", "=head/2"]),
                (
                    "cut",
                    "keeper_hole",
                    ["y", "$keeper", "=-pin", "$z", "=2*pin", "=wire/2+0.1"],
                ),
            ),
            part(
                "keeper",
                [
                    "=keeper-wire/2",
                    "=-reach-wire/2",
                    "=z-wire/2",
                    "=keeper+wire/2",
                    "=reach+wire/2",
                    "=z+pin",
                ],
                ["y", "$keeper", -1, "$z", 2, "=wire/4"],
                (
                    "add",
                    "formed",
                    [
                        "sweep",
                        "$keeper",
                        "=-reach",
                        "=z+pin",
                        "=wire/2",
                        0,
                        "$keeper",
                        "=-reach",
                        "$z",
                        "$bend",
                        "$keeper",
                        "$reach",
                        "$z",
                        "$bend",
                        "$keeper",
                        "$reach",
                        "=z+pin",
                    ],
                ),
            ),
        ],
    }
