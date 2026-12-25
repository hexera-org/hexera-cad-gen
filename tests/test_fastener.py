import math
import unittest
from dataclasses import replace
from itertools import product as corners
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, fastener, product, seats
from ops import bolted_cartridge as study


class FastenerTests(unittest.TestCase):
    def setUp(self):
        self.p = study.pattern({"bolts": 7, "journal": 20})
        self.s = fastener.Stack()

    def test_projection_corner_crosscheck(self):
        choice = fastener.plan(self.p, self.s)
        self.assertEqual(choice["selected"]["length_mm"], 24)
        self.assertAlmostEqual(choice["min_radial_mm"], 0.27)
        for candidate in choice["candidates"]:
            values = [
                candidate["length_mm"]
                + a
                - (8 + b)
                - (6 + c)
                - (1.6 + d)
                - (1.6 + e)
                - (5 + f)
                for a, b, c, d, e, f in corners(
                    *[(-v, v) for v in (0.1, 0.1, 0.1, 0.05, 0.05, 0.05)]
                )
            ]
            self.assertAlmostEqual(candidate["projection_mm"][0], min(values))
            self.assertAlmostEqual(candidate["projection_mm"][1], max(values))
            self.assertEqual(candidate["accepted"], all(1 <= v <= 3 for v in values))
        self.assertEqual(
            fastener.plan(self.p, replace(self.s, plate=8))["selected"]["length_mm"], 26
        )

    def test_incompatible_hardware(self):
        for changes in (
            {"lengths": (20, 22, 26, 28)},
            {"socket_radius": 8},
            {"shank_error": 0.25},
            {"offset": 0.4},
            {"length_error": -1},
            {"lengths": (True,)},
            {"washer": 0},
            {"washer_radius": 4},
            {"nut": float("nan")},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                fastener.plan(self.p, replace(self.s, **changes))

    def test_placements_and_seat_counts(self):
        for count in range(4, 8):
            p = replace(self.p, count=count)
            parts = product.expand(fastener.hardware(p, self.s))
            self.assertEqual(len(parts["plate"][0]), count + 1)
            instances, contacts = fastener.layout(p, self.s)
            names = ["housing", "sleeve", *instances]
            self.assertEqual(len(names), 3 + 4 * count)
            self.assertEqual(len(seats.contract(names, contacts)), 4 * count + 1)
            self.assertEqual({kind for kind, _ in instances.values()}, parts.keys())

    def test_reject_unknown_screen_before_output(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            root.mkdir(mode=0o700)
            (root / "screen.json").write_bytes(
                attachment.encode({"schema": study.mount_screen.SCHEMA})
            )
            output = Path(tmp) / "out"
            with self.assertRaisesRegex(ValueError, "unexpected mounting"):
                study.run(root, output, expected="wrong")
            self.assertFalse(output.exists())

    def test_head_contact_does_not_hide_shank_clearance(self):
        # Independent wall evidence; minimum pair distance is zero at the
        # upper washer, but its bore must still clear the shank.
        p = replace(self.p, count=4)
        report = {"walls": {"housing": [], "plate": []}, "pairs": []}
        rows = {"plate": {"bounds": [0, 0, -22, 0, 0, -16]}}
        for i, (x, y) in enumerate(p.centers()):
            bolt = f"bolt_{i}"
            for name, r, z, top in (
                (bolt, 3, -30.4, -6.4),
                ("housing", 3.5, -16, -8),
                ("plate", 3.5, -22, -16),
                (f"upper_{i}", 3.6, -8, -6.4),
                (f"lower_{i}", 3.6, -23.6, -22),
                (f"nut_{i}", 3.15, -28.6, -23.6),
            ):
                rows[name] = {"bounds": [0, 0, z, 0, 0, top]}
                report["walls"].setdefault(name, []).append(
                    {
                        "axis": "z",
                        "inward": name != bolt,
                        "radius_mm": r,
                        "rims_mm": [[x, y, z], [x, y, top]],
                        "area_mm2": math.tau * r * (top - z),
                    }
                )
                if name != bolt:
                    report["pairs"].append(
                        {
                            "parts": [bolt, name],
                            "distance_mm": 0 if name.startswith("upper") else r - 3,
                        }
                    )
        stations = study.check_stack(report, rows, p, self.s)
        self.assertAlmostEqual(stations[0]["clearances_mm"]["upper_0"], 0.6)
        for rim in report["walls"]["upper_0"][0]["rims_mm"]:
            rim[0] += 0.2
        with self.assertRaisesRegex(ValueError, "installed bore"):
            study.check_stack(report, rows, p, self.s)
