import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import arcs, sketch
from data_gen.cad import discovery, reach, session
from data_gen.isolation import ROOT
from data_gen.strict import loads

from .test_discovery import LONG, SHORT
from .test_integrity import BOUNDS, PLATE, features, probe
from .test_milling import SEAT
from .test_pockets import profile
from .test_session import STOCK, TASK

RECT = ["box", 3, 3, 1, 24, 14, 6]
SLOT = ["arcprofile", 15, 10, 1, 6, 4, -7, -3, 0, 7, -3, 1, 7, 3, 0, -7, 3, 1]
SPLIT = loads((ROOT / "examples/floor-coverage.json").read_bytes())["program"][1][
    "shape"
]


def screen(shape, tools=(LONG,), minimum=0.8, **query):
    return probe(
        [PLATE, shape],
        discover_access={
            "tools": list(tools),
            "minimum_floor_fraction": minimum,
            **query,
        },
    )["discovery"]


def trial(row, index=0):
    return row["features"][0]["trials"][index]["zmax"]


class ReachTests(unittest.TestCase):
    def test_rectangle_corner_loss_and_rotated_frame(self):
        for shape, area in ((RECT, 336), (["rotbox", 15, 10, 1, 14, 8, 6, 27], 112)):
            row = screen(shape)
            self.assertEqual(row["status"], "pass")
            c = trial(row)["coverage"]
            self.assertAlmostEqual(c["unreachable_mm2"], (4 - math.pi) * 4)
            self.assertAlmostEqual(c["reachable_mm2"], area - (4 - math.pi) * 4)
            self.assertEqual(c["entries_checked"], 1)
            self.assertAlmostEqual(c["missed_distance_mm"], 2 * (math.sqrt(2) - 1))
            self.assertEqual(c["missed_point_mm"][2], 1)
            self.assertFalse(c["holder_limited"])
        self.assertEqual(screen(RECT, minimum=1)["status"], "fail")

    def test_capsule_all_floor_and_zero_width_centerline(self):
        row = screen(SLOT, minimum=1)
        self.assertEqual(row["status"], "pass")
        c = trial(row)["coverage"]
        self.assertAlmostEqual(c["center_area_mm2"], 28 + math.pi)
        self.assertAlmostEqual(c["unreachable_mm2"], 0)
        self.assertEqual(
            screen(SLOT, [{**LONG, "cutter_radius_mm": 3}])["status"], "unverified"
        )

    def test_narrow_passage_retraction_and_two_checked_entries(self):
        row = screen(SPLIT)
        self.assertEqual(row["status"], "pass")
        c = trial(row)["coverage"]
        self.assertEqual(c["center_components"], 2)
        self.assertEqual(c["entries_checked"], 2)
        access = row["suggested"]["access"]
        self.assertEqual(len(access), 2)
        self.assertLess(access[0]["tip_mm"][0], 10)
        self.assertGreater(access[1]["tip_mm"][0], 16)
        self.assertEqual(
            probe([PLATE, SPLIT], billet_milling=row["suggested"])["status"], "pass"
        )
        blocked = screen(SPLIT, single_entry=True)
        self.assertEqual(blocked["status"], "fail")
        self.assertNotIn("suggested", blocked)

    def test_smaller_cutter_changes_recommendation(self):
        row = screen(
            SPLIT, [LONG, {**LONG, "cutter_radius_mm": 0.75}], 0.99, single_entry=True
        )
        self.assertEqual(row["features"][0]["tool_index"], 1)
        self.assertEqual(trial(row)["status"], "fail")
        self.assertLess(trial(row)["coverage"]["fraction"], 0.88)
        c = trial(row, 1)["coverage"]
        self.assertEqual(c["center_components"], 1)
        self.assertAlmostEqual(c["unreachable_mm2"], 2 * (4 - math.pi) * 0.75**2)
        self.assertGreater(c["fraction"], 0.99)

    def test_exact_neck_is_inconclusive_not_a_cut_suggestion(self):
        row = screen(SPLIT, [{**LONG, "cutter_radius_mm": 1}])
        self.assertEqual(row["status"], "unverified")
        self.assertTrue(trial(row)["coverage_unresolved"])
        self.assertNotIn("repair_trial", row)

    def test_island_topology_and_concave_corner_loss(self):
        island = profile([3, 3, 27, 3, 27, 17, 3, 17], [10, 6, 10, 14, 20, 14, 20, 6])
        row = screen(island, [LONG, {**LONG, "cutter_radius_mm": 1}])
        self.assertEqual(trial(row)["coverage"]["center_components"], 2)
        self.assertEqual(trial(row, 1)["coverage"]["center_components"], 1)
        self.assertAlmostEqual(
            trial(row, 1)["coverage"]["unreachable_mm2"], 4 - math.pi
        )
        elbow = profile([2, 2, 26, 2, 26, 8, 8, 8, 8, 18, 2, 18])
        self.assertAlmostEqual(
            trial(screen(elbow))["coverage"]["unreachable_mm2"], 5 * (4 - math.pi)
        )

    def test_short_holder_is_conservative(self):
        row = screen(RECT, [SHORT], 0.8)
        self.assertEqual(row["status"], "unverified")
        c = trial(row)["coverage"]
        self.assertTrue(c["holder_limited"])
        self.assertEqual(c["clearance_radius_mm"], 5.25)
        self.assertAlmostEqual(c["center_area_mm2"], 13.5 * 3.5)
        self.assertAlmostEqual(
            c["reachable_mm2"], 13.5 * 3.5 + 2 * 2 * (13.5 + 3.5) + math.pi * 4
        )

    def test_no_pocket_or_occlusion_does_not_claim_coverage(self):
        self.assertEqual(screen(SEAT)["status"], "unverified")
        row = probe(
            [PLATE, ["box", 4, 4, 1, 22, 12, 3], ["box", 8, 6, 3, 14, 8, 5]],
            discover_access={"tools": [LONG], "minimum_floor_fraction": 0.9},
        )
        self.assertTrue(row["discovery"]["occluded"])
        self.assertNotIn("suggested", row["discovery"])

    def test_coverage_only_in_public_inspections(self):
        query = {"tools": [LONG], "minimum_floor_fraction": 0.99}
        with self.assertRaises(ValueError):
            session.validate(
                {**TASK, "private": {**TASK["private"], "discover_access": query}}
            )
        with TemporaryDirectory() as tmp:
            calls = [
                {"tool": "inspect", "discover_access": q}
                for q in (query, {"tools": [LONG]})
            ]
            program = features(PLATE, RECT)
            chosen, row = session.act(
                {"tool": "batch", "calls": calls},
                program,
                {"bounds": BOUNDS, "parameters": {}},
                Path(tmp),
            )
            self.assertEqual(chosen, program)
            self.assertEqual(
                [r["discovery"]["status"] for r in row["results"]], ["fail", "pass"]
            )
            self.assertEqual(row["status"], "pass")

    def test_query_validation_before_dispatch(self):
        with patch.object(session, "attempt") as worker:
            for q in [
                {"minimum_floor_fraction": n} for n in (True, 0, -1, 1.1, "0.5", None)
            ] + [
                {"single_entry": True},
                {"single_entry": 1, "minimum_floor_fraction": 0.8},
            ]:
                with self.subTest(query=q), self.assertRaises(ValueError):
                    probe([PLATE, RECT], discover_access={"tools": [LONG], **q})
            worker.assert_not_called()

    def test_entry_budget_and_lost_component_veto(self):
        route = {"status": "pass", "coverage": {"entries_mm": [[2, 3, 1], [7, 3, 1]]}}
        with patch.object(discovery.milling, "inspect") as worker:
            self.assertEqual(
                discovery._verify_entries(route, LONG, "zmax", {}, BOUNDS, [], 1), 1
            )
            worker.assert_not_called()
        self.assertEqual(route["status"], "unverified")
        self.assertTrue(route["entry_budget_exceeded"])
        contours = [
            [arcs.Edge(a, b, 0) for a, b in sketch.segments(loop)]
            for loop in sketch.loops(SPLIT)
        ]
        centers = reach._outline(contours, 2)
        swept = reach._outline(centers, -2)
        with self.assertRaises(ValueError):
            reach._audit(contours, centers[:1], swept, 2, 2)

    def test_missing_entry_evidence_and_disagreement_fail_closed(self):
        query = {"tools": [LONG], "minimum_floor_fraction": 0.8}
        row = screen(RECT)
        del trial(row)["coverage"]["entries_checked"]
        self.assertEqual(
            discovery.feedback(row, [LONG], BOUNDS, [STOCK], query=query)["status"],
            "unverified",
        )
        with patch.object(reach, "measure", side_effect=ValueError):
            route = {"status": "pass", "depth_mm": 5}
            discovery._coverage(route, [], LONG, query, {}, "zmax")
            self.assertEqual(route["status"], "unverified")
