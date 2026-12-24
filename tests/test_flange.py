import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import flange
from ops.mechanical_vision import make

PLATE = flange.Pattern(
    count=4,
    pitch_radius=20,
    hole_radius=2,
    bottom=0,
    top=5,
    register_radius=6,
    register_end=5,
    support="zmin",
    stock=2,
    relief_range=(3, 4),
)


def wall(x, y, r):
    return {
        "axis": "z",
        "inward": True,
        "radius_mm": r,
        "rims_mm": [[x, y, 0], [x, y, 5]],
        "area_mm2": math.tau * r * 5,
    }


def coupon(*extra):
    with TemporaryDirectory() as tmp:
        steps = [("add", ["ring_z", 0, 0, 0, 5, 6, 28])]
        steps.extend(("cut", ["z", x, y, -1, 7, 2]) for x, y in PLATE.centers())
        return make([*steps, *extra], Path(tmp) / "coupon").read_bytes()


class FlangeTests(unittest.TestCase):
    def test_pattern_validation(self):
        for change in (
            {"count": True},
            {"count": 35},
            {"bottom": 5},
            {"stock": 0},
            {"register_end": 4},
            {"support": "xmin"},
            {"relief_range": (2, 5)},
            {"pitch_radius": float("nan")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(PLATE, **change)

    def test_matching_is_bijective(self):
        walls = [wall(0, 0, 6), *[wall(x, y, 2) for x, y in PLATE.centers()]]
        self.assertEqual(
            flange.match(PLATE, walls, 5), flange.match(PLATE, walls[::-1], 5)
        )
        for candidate in (
            walls[1:],
            walls + [walls[1]],
            walls[:-1] + [walls[1]],
            walls[:-1] + [wall(0, -20.01, 2)],
            walls + [wall(10, 10, 3)],
            walls + [wall(x, y, 2.01) for x, y in PLATE.centers(0.5)],
            walls + [wall(x, y, 3) for x, y in PLATE.centers(0.45)],
        ):
            with self.subTest(n=len(candidate)), self.assertRaises(ValueError):
                flange.match(PLATE, candidate, len(candidate))
        with self.assertRaisesRegex(ValueError, "unresolved"):
            flange.match(PLATE, walls, 6)
        walls[2]["area_mm2"] -= 1
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            flange.match(PLATE, walls, 5)

    def test_real_reliefs_and_stock(self):
        raw = coupon(*[("cut", ["z", x, y, -1, 7, 3]) for x, y in PLATE.centers(0.5)])
        row = flange.inspect(raw, PLATE, tool_end=10)
        self.assertEqual(
            (row["openings"], len(row["bolts"]), len(row["reliefs"])), (9, 4, 4)
        )
        self.assertFalse(row["manufacturing_qualified"])
        top = replace(PLATE, support="zmax", register_end=0)
        self.assertEqual(flange.inspect(raw, top, tool_end=-5)["openings"], 9)
        with self.assertRaisesRegex(ValueError, "unexpected support"):
            flange.inspect(raw, replace(PLATE, relief_range=None))

    def test_real_unsafe_variants(self):
        for extra, issue in [
            (("cut", ["z", 12, 12, -1, 7, 2]), "unexpected support"),
            (("cut", ["box", 10, 10, -1, 4, 4, 7]), "unresolved"),
            (("cut", ["box", 23, -1, -1, 6, 2, 7]), "stock or access"),
            (("add", ["box", 23, -1, 5, 2, 2, 3]), "stock or access"),
            (("cut", ["z", 20, 0, 4, 2, 3]), "missing or ambiguous"),
        ]:
            with self.subTest(extra=extra):
                raw = coupon(extra)
                with self.assertRaisesRegex(ValueError, issue):
                    flange.inspect(raw, PLATE, tool_end=10)
