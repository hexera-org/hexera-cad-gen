import math
import unittest
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen import arcs
from data_gen.cad import discovery, pockets, session
from data_gen.isolation import ROOT
from data_gen.strict import loads

from .test_discovery import LONG, discover
from .test_integrity import PLATE, features, probe


def profile(*loops):
    shape = ["profile", 0, 0, 1, 6]
    for coords in loops:
        shape.extend([len(coords) // 2, *coords])
    return shape


class PocketTests(unittest.TestCase):
    def test_reflex_corner_optimum_outside_centroid(self):
        # Two 6 mm arms. Maximal disk touches both outer lines and reflex vertex.
        shape = profile([2, 2, 26, 2, 26, 8, 8, 8, 8, 18, 2, 18])
        row = discover(shape)
        self.assertEqual(row["status"], "pass")
        (floor,) = row["features"]
        optimum = 6 * (2 - math.sqrt(2))
        self.assertLessEqual(floor["radius_limit_mm"], optimum + 1e-9)
        self.assertGreaterEqual(floor["radius_upper_mm"], optimum - 1e-9)
        self.assertLess(floor["radius_upper_mm"] - floor["radius_limit_mm"], 0.001)
        self.assertLess(
            math.dist(floor["tips"]["zmax"], [2 + optimum, 2 + optimum, 1]), 0.003
        )
        self.assertEqual(floor["obstruction_mm3"], 0)
        self.assertEqual(
            probe([PLATE, shape], billet_milling=row["suggested"])["status"], "pass"
        )

    def test_centroid_on_island_exact_slot_width_and_oversize(self):
        shape = profile([3, 3, 27, 3, 27, 17, 3, 17], [10, 6, 10, 14, 20, 14, 20, 6])
        row = discover(
            shape, tools=[{**LONG, "cutter_radius_mm": v} for v in (3.6, 3.5)]
        )
        self.assertEqual(row["status"], "pass")
        (floor,) = row["features"]
        self.assertEqual(floor["islands"], 1)
        self.assertAlmostEqual(floor["floor_area_mm2"], 256)
        self.assertAlmostEqual(floor["radius_limit_mm"], 3.5)
        self.assertEqual(floor["tool_index"], 1)
        self.assertGreater(floor["trials"][0]["zmax"]["cutter_collision_mm3"], 0)
        self.assertAlmostEqual(abs(floor["tips"]["zmax"][0] - 15), 8.5)

    def test_rotated_rectangular_pocket(self):
        row = discover(["rotbox", 15, 10, 1, 14, 8, 6, 27])
        self.assertEqual(row["status"], "pass")
        (floor,) = row["features"]
        self.assertTrue(floor["rectangular"])
        self.assertAlmostEqual(floor["radius_limit_mm"], 4)
        self.assertLess(math.dist(floor["tips"]["zmax"], [15, 10, 1]), 1e-6)

    def test_full_circle_island_and_no_false_boss_target(self):
        program = features(
            PLATE, ["box", 2, 2, 1, 26, 16, 7], ["z", 15, 10, 0.75, 4, 3]
        )
        program[-1]["op"] = "add"
        with TemporaryDirectory() as tmp:
            row = session.measure(
                program, PLATE[1:], {}, [], Path(tmp), discover_access={"tools": [LONG]}
            )
        self.assertEqual(row["discovery"]["status"], "pass")
        (floor,) = row["discovery"]["features"]
        self.assertEqual(floor["islands"], 1)
        self.assertAlmostEqual(floor["floor_area_mm2"], 26 * 16 - 9 * math.pi)
        self.assertEqual(floor["obstruction_mm3"], 0)
        self.assertGreater(math.dist(floor["tips"]["zmax"], [15, 10, 1]), 8)

    def test_slot_and_island_example(self):
        data = loads((ROOT / "examples/pocket-access.json").read_bytes())
        with TemporaryDirectory() as tmp:
            result = session.measure(
                data["program"],
                data["bounds"],
                {},
                [],
                Path(tmp),
                discover_access=data["discover_access"],
            )
        report = result["discovery"]
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["unsupported_cylinders"], 0)
        first, slot = report["features"]
        self.assertEqual(first["islands"], 1)
        self.assertEqual(slot["circular_spans"], 2)
        self.assertAlmostEqual(slot["floor_area_mm2"], 96 + 16 * math.pi)
        self.assertEqual([f["tool_index"] for f in (first, slot)], [1, 1])

    def test_off_center_ledge_blocks_clear_centerline(self):
        row = discover(["box", 4, 4, 1, 22, 12, 3], ["box", 8, 6, 3, 14, 8, 5])
        self.assertTrue(row["occluded"])
        self.assertEqual(row["status"], "fail")
        floor = next(f for f in row["features"] if "zmax" in f["tips"])
        self.assertEqual(floor["trials"][0]["zmax"]["status"], "pass")
        self.assertAlmostEqual(floor["obstruction_mm3"], (22 * 12 - 14 * 8) * 2)
        self.assertNotIn("suggested", row)
        self.assertNotIn("repair_trial", row)

    def test_unknown_fit_does_not_dispatch_or_propose(self):
        feature = {
            "radius_limit_mm": 1.999,
            "radius_upper_mm": 2.001,
            "tips": {"zmax": [5, 5, 2]},
        }
        with patch.object(discovery.milling, "inspect") as worker:
            row = discovery._trial({}, feature, "zmax", LONG, PLATE[1:], [])
        worker.assert_not_called()
        self.assertEqual(row["status"], "unverified")
        self.assertTrue(row["unresolved_fit"])

    def test_open_or_disconnected_wires_refused(self):
        points = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])
        edges = [arcs.Edge(a, b, 0) for a, b in pairwise(points)]
        with self.assertRaises(ValueError):
            pockets._wire([(e, e.left) for e in edges])
