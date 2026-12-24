import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, product, seats
from ops.mechanical_vision import make


class SeatTests(unittest.TestCase):
    def test_seat_is_directed_and_unique(self):
        for invalid in (
            [],
            [("a", "a", 0, 1)],
            [("a", "b", 0, 1), ("b", "a", 0, 1)],
            [("a", "c", 0, 1)],
            [("a", "b", 0, 0)],
            [("a", "b", True, 1)],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                seats.contract(["a", "b"], invalid)

    def test_touch_requires_declared_area_and_empty_intersection(self):
        for area, overlap in [(0, 0), (float("nan"), 0), (10, 0.00001), (8.99, 0)]:
            row = {
                "area_mm2": area,
                "distance_mm": 0,
                "nearest_mm": [[0, 0, 0]] * 2,
                "overlap_mm3": overlap,
            }
            with (
                self.subTest(area=area, overlap=overlap),
                self.assertRaises(ValueError),
            ):
                seats.verify({"minimum_mm2": 9}, row)

    def test_actual_annulus_and_wrong_plane(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            members = {}
            solids = {}
            for name, z, r, R in [("upper", 3, 2, 6), ("lower", 0, 3, 8)]:
                raw = make(
                    [("add", ["ring_z", 0, 0, z, 3, r, R])], folder / name
                ).read_bytes()
                members[name] = {
                    "step_sha256": attachment.digest(raw),
                    "volume_mm3": math.pi * 3 * (R**2 - r**2),
                }
                solids[name] = raw

            def build(rule):
                return product.assemble(
                    folder, members, solids=solids, bearing_seats=rule
                )

            for rule in (
                None,
                [("lower", "upper", 3, 86)],
                [("lower", "upper", 2, 10)],
                [("upper", "lower", 3, 10)],
            ):
                with self.subTest(rule=rule), self.assertRaises(ValueError):
                    build(rule)
                self.assertFalse((folder / "assembly.step").exists())
            row = build([("lower", "upper", 3, 84)])["pairs"][0]
            self.assertAlmostEqual(row["seat"]["area_mm2"], 27 * math.pi)
            self.assertEqual(row["overlap_mm3"], 0)
