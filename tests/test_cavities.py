import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import cavities, discovery, explore, redesign, remnants, session
from data_gen.run import attempt
from data_gen.strict import loads

from .test_integrity import features, probe
from .test_reach import SPLIT
from .test_redesign import EXAMPLES

EXAMPLE = loads((EXAMPLES / "branching-pocket.json").read_bytes())
BOUNDS = EXAMPLE["bounds"]
BLANK, MOUTH, SEAT, SLOT = [s["shape"] for s in EXAMPLE["program"]]
QUERY = EXAMPLE["discover_access"]
CORRECT = loads((EXAMPLES / "corrective-tooling.json").read_bytes())["discover_access"]
ROUGH, FINE = QUERY["tools"]
BLOCKED = ["box", 6, 12, 6, 14, 18, 11]


def screen(*shapes, **options):
    return probe([BLANK, *shapes], BOUNDS, discover_access={**QUERY, **options})[
        "discovery"
    ]


class CavityTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_shared_opening_and_optimal_sibling_order(self):
        row = screen(MOUTH, SEAT, SLOT)
        self.assertEqual(row["status"], "pass")
        self.assertEqual([n["parent"] for n in row["nodes"]], [-1, 0, 0])
        self.assertEqual([n["eligible_tools"] for n in row["nodes"]], [[0], [1], [0]])
        self.assertEqual(row["orders_considered"], 2)
        self.assertEqual([s["level"] for s in row["plan"]], [0, 2, 1])
        self.assertEqual(row["summary"]["tool_changes"], 1)
        slot = 100 + math.pi * 25
        self.assertAlmostEqual(row["nodes"][0]["floor_area_mm2"], 1624 - 252 - slot)
        expected = 1624 * 6 + 252 * 4 + slot * 6
        self.assertAlmostEqual(row["projected_stock_mm3"], expected)
        for stage in row["plan"]:
            expected -= stage["new_mm3"]
            self.assertAlmostEqual(stage["residual_mm3"], expected)
        self.assertAlmostEqual(expected, (5 * 4 * 6 + 4 * 4) * (1 - math.pi / 4))
        self.assertEqual(row["plan"][1]["fraction"], 1)
        self.assertEqual(
            probe([BLANK, MOUTH, SEAT, SLOT], BOUNDS, billet_milling=row["suggested"])[
                "status"
            ],
            "pass",
        )

    def test_roughing_removes_bulk_once_before_finishing(self):
        row = screen(MOUTH, SEAT, SLOT, roughing_radius_mm=2)
        self.assertEqual(row["status"], "pass")
        self.assertEqual([s["level"] for s in row["plan"]], [0, 2, 1, 1])
        self.assertEqual([s["tool_index"] for s in row["plan"]], [0, 0, 0, 1])
        rough, finish = row["plan"][-2:]
        self.assertEqual([rough["pass"], finish["pass"]], ["rough", "finish"])
        self.assertNotIn("fraction", rough)
        corner = 1 - math.pi / 4
        self.assertAlmostEqual(rough["new_mm3"], 1008 - 64 * corner)
        self.assertAlmostEqual(finish["new_mm3"], 48 * corner)
        self.assertAlmostEqual(row["summary"]["fine_cut_mm3"], 48 * corner)
        self.assertAlmostEqual(row["summary"]["residual_mm2"], 24 * corner)
        self.assertGreaterEqual(row["summary"]["fraction"], 0.99)
        self.assertEqual(row["summary"]["tool_changes"], 1)
        left = row["projected_stock_mm3"]
        for stage in row["plan"]:
            left -= stage["new_mm3"]
            self.assertAlmostEqual(stage["residual_mm3"], left)
        self.assertAlmostEqual(left, 136 * corner)
        self.assertEqual(len(row["suggested"]["access"]), 4)
        self.assertEqual(
            probe([BLANK, MOUTH, SEAT, SLOT], BOUNDS, billet_milling=row["suggested"])[
                "status"
            ],
            "pass",
        )

    def test_roughing_respects_single_entry_and_holder_sweep(self):
        for opts in (
            {"single_entry": True},
            {"tools": [{**ROUGH, "holder_radius_mm": 9}, FINE]},
        ):
            row = screen(MOUTH, SEAT, roughing_radius_mm=2, **opts)
            self.assertEqual(row["status"], "pass")
            self.assertEqual([s["level"] for s in row["plan"]], [0, 1])
            self.assertGreater(row["summary"]["fine_cut_mm3"], 1000)

    def test_parent_finishes_before_child_and_uses_final_opening(self):
        fine = {**FINE, "stickout_mm": 7}
        row = screen(MOUTH, SEAT, tools=[ROUGH, fine], roughing_radius_mm=2)
        self.assertEqual(row["status"], "pass")
        self.assertEqual([s["level"] for s in row["plan"]], [0, 0, 1, 1])
        self.assertEqual(row["summary"]["tool_changes"], 3)
        self.assertAlmostEqual(row["summary"]["residual_mm3"], 46 * (1 - math.pi / 4))

    def test_residual_map_matches_corner_moments_and_final_layers(self):
        row = screen(MOUTH, SEAT, SLOT, roughing_radius_mm=2, residual_map=True)
        self.assertEqual(row["status"], "pass")
        self.assertEqual([len(s["remnants"]) for s in row["plan"]], [5, 0, 4, 4])
        self.assertEqual(row["summary"]["remnant_count"], 9)
        corner = 1 - math.pi / 4
        self.assertAlmostEqual(row["summary"]["largest_remnant_mm3"], 24 * corner)
        for stage in row["plan"]:
            self.assertAlmostEqual(
                sum(r["volume_mm3"] for r in stage["remnants"]),
                stage["layer_residual_mm3"],
            )
        for stage, radius in zip(row["plan"][-2:], (2, 1), strict=True):
            part = stage["remnants"][0]
            self.assertEqual(part["source_spans"], [[0, 0], [0, 3]])
            self.assertEqual(
                part["bounds_mm"], [10, 12, 6, 10 + radius, 12 + radius, 10]
            )
            self.assertAlmostEqual(part["volume_mm3"], 4 * radius**2 * corner)
            offset = radius * (5 / 6 - math.pi / 4) / corner
            for actual, expected in zip(
                part["centroid_mm"], [10 + offset, 12 + offset, 8], strict=True
            ):
                self.assertAlmostEqual(actual, expected)

    def test_map_rejects_incomplete_or_displaced_fragments(self):
        query = {**QUERY, "residual_map": True}
        case = {
            "id": "map",
            "spec": {"bounds": BOUNDS, "regions": []},
            "steps": EXAMPLE["program"],
            "values": {},
            "discover_access": query,
        }
        result = attempt(case, self.root, 30, preview=True)
        for fault in ("lost", "duplicate", "volume", "center", "bounds", "bool"):
            data = deepcopy(result["discovery"])
            parts = data["nodes"][1]["trials"][1]["fragments"]
            if fault == "lost":
                parts.pop()
            elif fault == "duplicate":
                parts[0] = parts[1]
            elif fault == "bool":
                parts[0][6] = False
            else:
                parts[0][{"volume": 0, "center": 1, "bounds": 4}[fault]] += 0.01
            report = discovery.feedback(
                data,
                query["tools"],
                BOUNDS,
                case["steps"],
                query=query,
                facts=result["facts"],
            )
            self.assertEqual(report, {"status": "unverified"}, fault)

    def test_over_limit_map_is_diagnostic_only(self):
        row = screen(MOUTH, SEAT, SLOT, residual_map=True, maximum_residual_mm3=29)
        self.assertEqual(row["status"], "fail")
        self.assertNotIn("plan", row)
        self.assertNotIn("suggested", row)
        layers = row["defect"]["layers"]
        self.assertEqual([len(s["remnants"]) for s in layers], [5, 4, 0])
        self.assertAlmostEqual(
            sum(r["volume_mm3"] for s in layers for r in s["remnants"]),
            row["defect"]["residual_mm3"],
        )
        self.assertEqual(row["nodes"][1]["contours_uv"][0][0], [10, 12, 0])
        blocked = screen(MOUTH, BLOCKED, SLOT, residual_map=True)
        self.assertNotIn("layers", blocked["defect"])

    def test_per_region_limit_selects_least_fine_cut(self):
        corner = 1 - math.pi / 4
        # Each corner leaves (1 - pi/4) * radius² * layer thickness.
        # At 2 mm³ the 6 mm mouth needs a finer tool than the 4 mm seat.
        for limit, mouth, seat in ((3, 1, 1), (2, 2, 1), (1.5, 2, 2)):
            row = screen(MOUTH, SEAT, SLOT, **{**CORRECT, "maximum_remnant_mm3": limit})
            self.assertEqual(row["status"], "pass")
            self.assertEqual(
                [s["tool_index"] for s in row["plan"]], [0, mouth, 0, 0, seat]
            )
            self.assertLessEqual(row["summary"]["largest_remnant_mm3"], limit)
            for step in row["plan"]:
                if step.get("pass") != "finish":
                    continue
                radius = CORRECT["tools"][step["tool_index"]]["cutter_radius_mm"]
                self.assertEqual(
                    len(step["corrections"]), 5 if step["level"] == 0 else 4
                )
                for i, correction in enumerate(step["corrections"]):
                    self.assertEqual(correction["rough_index"], i)
                    self.assertEqual(correction["finish_indices"], [i])
                    self.assertAlmostEqual(
                        correction["new_mm3"],
                        (4 - radius**2) * corner * step["thickness_mm"],
                    )
                    self.assertAlmostEqual(
                        correction["remaining_mm3"],
                        radius**2 * corner * step["thickness_mm"],
                    )
        loose = screen(MOUTH, SEAT, SLOT, **{**CORRECT, "maximum_remnant_mm3": 6})
        self.assertEqual(loose["summary"]["fine_cut_mm3"], 0)
        self.assertEqual(loose["summary"]["operations"], 3)

    def test_remnant_limit_rejects_and_preserves_clearance(self):
        row = screen(MOUTH, SEAT, SLOT, **{**CORRECT, "maximum_remnant_mm3": 1})
        self.assertEqual(row["status"], "fail")
        self.assertNotIn("suggested", row)
        self.assertGreater(row["defect"]["largest_remnant_mm3"], 1)
        self.assertLess(row["defect"]["residual_mm3"], 50)
        rough, mid, small = CORRECT["tools"]
        row = screen(
            MOUTH,
            SEAT,
            SLOT,
            **{**CORRECT, "tools": [rough, {**mid, "holder_radius_mm": 8}, small]},
        )
        self.assertEqual(row["status"], "pass")
        self.assertEqual(
            [s["tool_index"] for s in row["plan"] if s["level"] == 1], [0, 2]
        )

    def test_remnant_split_and_disappearance(self):
        def box(x, width):
            return redesign._contours(
                ["profile", 0, 0, 0, 1, 4, x, 0, x + width, 0, x + width, 1, x, 1]
            )

        before = ([{"volume_mm3": 5}, {"volume_mm3": 1}], [box(0, 5), box(6, 1)])
        after = ([{"volume_mm3": 1}, {"volume_mm3": 1}], [box(0, 1), box(4, 1)])
        rows = remnants.corrections(before, after, 4)
        self.assertEqual([r["finish_indices"] for r in rows], [[0, 1], []])
        self.assertEqual([r["new_mm3"] for r in rows], [3, 1])
        with self.assertRaises(ValueError):
            remnants.corrections(before, after, 5)

    def test_remnant_limit_contract(self):
        for value in (False, -1, math.inf, "2"):
            with self.assertRaises(ValueError):
                discovery.contract({**CORRECT, "maximum_remnant_mm3": value})
        with self.assertRaises(ValueError):
            discovery.contract({**QUERY, "maximum_remnant_mm3": 3})

    def test_residual_map_contract(self):
        for change in (
            {"residual_map": 1},
            {"residual_map": True, "cavity_tree": False},
        ):
            with self.assertRaises(ValueError):
                discovery.contract({**QUERY, **change})
        self.assertNotIn("remnants", screen(MOUTH, SEAT)["plan"][0])

    def test_joint_sweep_evidence_required(self):
        query = {**QUERY, "roughing_radius_mm": 2}
        case = {
            "id": "tree",
            "spec": {"bounds": BOUNDS, "regions": []},
            "steps": EXAMPLE["program"],
            "values": {},
            "discover_access": query,
        }
        result = attempt(case, self.root, 30, preview=True)
        for field in ("stock_cells", "stock_checks"):
            data = deepcopy(result["discovery"])
            data["nodes"][1][field].clear()
            report = discovery.feedback(
                data,
                query["tools"],
                BOUNDS,
                case["steps"],
                query=query,
                facts=result["facts"],
            )
            self.assertEqual(report, {"status": "unverified"})

    def test_roughing_contract(self):
        for value in (True, 0, -1, "2", math.inf):
            with self.assertRaises(ValueError):
                discovery.contract({**QUERY, "roughing_radius_mm": value})
        with self.assertRaises(ValueError):
            discovery.contract({**QUERY, "cavity_tree": False, "roughing_radius_mm": 2})

    def test_equal_depth_siblings_and_history_independence(self):
        right = ["box", 37, 10, 6, 15, 10, 11]
        for cuts in ((MOUTH, SEAT, right), (right, SEAT, MOUTH)):
            row = screen(*cuts, maximum_residual_mm3=40)
            self.assertEqual([n["parent"] for n in row["nodes"]], [-1, 0, 0])
            self.assertEqual([s["thickness_mm"] for s in row["plan"]], [6, 4, 4])
            self.assertAlmostEqual(
                row["projected_stock_mm3"], 1624 * 6 + (252 + 150) * 4
            )

    def test_retained_island_is_not_a_child_opening(self):
        island = [
            "profile",
            0,
            0,
            6,
            11,
            4,
            10,
            12,
            24,
            12,
            24,
            30,
            10,
            30,
            4,
            14,
            18,
            14,
            22,
            18,
            22,
            18,
            18,
        ]
        row = screen(MOUTH, island, SLOT)
        self.assertEqual(row["floor_count"], 3)
        self.assertEqual(row["nodes"][1]["islands"], 1)
        self.assertAlmostEqual(row["nodes"][1]["stock_mm3"], (252 - 16) * 4)
        self.assertEqual(row["status"], "pass")

    def test_grandchild_checks_ancestors_not_sibling(self):
        bottom = ["box", 14, 16, 4, 6, 8, 13]
        options = {"minimum_floor_fraction": 0.95, "maximum_residual_mm3": 50}
        row = screen(MOUTH, SEAT, SLOT, bottom, **options)
        self.assertEqual(row["defect"]["holder_level"], 1)
        self.assertAlmostEqual(row["defect"]["clearance_mm"], -0.25)
        row = screen(
            MOUTH,
            SEAT,
            SLOT,
            bottom,
            tools=[ROUGH, {**FINE, "holder_radius_mm": 4}],
            **options,
        )
        self.assertEqual([n["parent"] for n in row["nodes"]], [-1, 0, 0, 1])
        self.assertEqual(row["orders_considered"], 3)
        self.assertEqual(row["status"], "pass")
        child = next(s for s in row["plan"] if s["level"] == 3)
        self.assertEqual(child["thickness_mm"], 2)
        self.assertEqual({m["level"] for m in child["holder_margins"]}, {0, 1})

    def test_vetoes_holder_sweep_and_stock_limit(self):
        report = screen(MOUTH, BLOCKED, SLOT)
        self.assertIn(1, report["nodes"][1]["eligible_tools"])
        self.assertEqual(report["status"], "fail")
        self.assertAlmostEqual(report["defect"]["clearance_mm"], -2.25)
        self.assertNotIn("suggested", report)
        row = screen(MOUTH, SEAT, SLOT, maximum_residual_mm3=29)
        self.assertEqual(row["status"], "fail")
        self.assertGreater(row["defect"]["residual_mm3"], 29)

    def test_interior_arc_extrema_and_enclosed_island(self):
        outer = redesign._contours(
            ["profile", 0, 0, 0, 1, 4, 0, 0, 30, 0, 30, 20, 0, 20]
        )
        inner = redesign._contours(
            ["arcprofile", 0, 0, 0, 1, 4, 8, 5, 0, 24, 5, 1, 24, 15, 0, 8, 15, 1]
        )
        self.assertAlmostEqual(cavities._gap(outer, inner), 1)
        hole = redesign._contours(
            ["profile", 0, 0, 0, 1, 4, 10, 8, 10, 12, 15, 12, 15, 8]
        )
        self.assertLess(cavities._gap(outer + hole, inner), 0)

    def test_disconnected_child_needs_two_verified_entries(self):
        outer = ["box", 2, 2, 10, 60, 40, 7]
        child = ["profile", 12, 12, 6, 11, *SPLIT[5:]]
        options = {
            "tools": [ROUGH],
            "maximum_residual_mm3": 150,
            "minimum_floor_fraction": 0.8,
        }
        report = screen(outer, child, **options)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(len(report["suggested"]["access"]), 3)
        blocked = screen(outer, child, **options, single_entry=True)
        self.assertEqual(blocked["status"], "fail")
        self.assertNotIn("suggested", blocked)

    def test_corrupt_or_incomplete_reports_fail_closed(self):
        case = {
            "id": "tree",
            "spec": {"bounds": BOUNDS, "regions": []},
            "steps": EXAMPLE["program"],
            "values": {},
            "discover_access": QUERY,
        }
        result = attempt(case, self.root, 30, preview=True)
        for fault in (
            "cycle",
            "lost",
            "volume",
            "entry",
            "offset",
            "budget",
            "stock",
            "tool",
        ):
            data = deepcopy(result["discovery"])
            node = data["nodes"][1]
            trial = node["trials"][1]
            if fault == "cycle":
                node["parent"] = 1
            elif fault == "lost":
                data["nodes"].pop()
            elif fault == "volume":
                trial["stock_cells"][0]["volume_mm3"] += 1
            elif fault == "entry":
                trial["entry_check"]["targets"].clear()
            elif fault == "offset":
                trial["coverage"]["entries_uv"][0][0] += 0.2
            elif fault == "budget":
                data["routes_budgeted"] = 0
            elif fault == "stock":
                node["blocked_mm3"] = 0.001
            else:
                trial["tool"]["holder_radius_mm"] -= 1
            row = discovery.feedback(
                data,
                QUERY["tools"],
                BOUNDS,
                case["steps"],
                query=QUERY,
                facts=result["facts"],
            )
            self.assertEqual(row["status"], "unverified", fault)
            self.assertNotIn("plan", row)

    def test_roughing_explore_and_promotion(self):
        compare = {
            "tool": "explore",
            "programs": [features(BLANK, MOUTH, s, SLOT) for s in (SEAT, BLOCKED)],
            "regions": [
                {
                    "id": "base",
                    "expect": "material",
                    "shape": ["box", 0, 0, 0, 64, 44, 3],
                }
            ],
            "discover_access": {
                **QUERY,
                "roughing_radius_mm": 2,
                "residual_map": True,
                "maximum_remnant_mm3": 6,
            },
        }
        actions = iter(
            [compare, {"tool": "promote", "turn": 1, "index": 0}, {"tool": "submit"}]
        )
        root = self.root / "draft"
        _, program = session.draft(
            {
                "brief": "Rough then finish the seat.",
                "bounds": BOUNDS,
                "parameters": {},
            },
            root,
            lambda _: next(actions),
            "offline",
            3,
        )
        row = loads((root / "turn-1/observation.json").read_bytes())
        self.assertEqual(row["frontier"], [0])
        candidate = row["candidates"][0]
        self.assertEqual(candidate["floor_order"], [[0, 2, 1, 1]])
        self.assertEqual(candidate["objectives"]["peak_floor_passes"], 4)
        self.assertAlmostEqual(
            candidate["objectives"]["peak_remnant_mm3"], 24 * (1 - math.pi / 4)
        )
        self.assertAlmostEqual(
            candidate["objectives"]["peak_fine_cut_mm3"], 48 * (1 - math.pi / 4)
        )
        self.assertIsNotNone(program)

    def test_exploration_and_promotion_recompute_branches(self):
        def damage(case, folder, *args, **kwargs):
            row = attempt(case, folder, *args, **kwargs)
            if folder.name == "turn-2":
                row["discovery"]["nodes"].pop()
            return row

        compare = {
            "tool": "explore",
            "programs": [features(BLANK, MOUTH, s, SLOT) for s in (SEAT, BLOCKED)],
            "regions": [
                {
                    "id": "base",
                    "expect": "material",
                    "shape": ["box", 0, 0, 0, 64, 44, 3],
                }
            ],
            "discover_access": QUERY,
        }
        actions = iter(
            [compare, {"tool": "promote", "turn": 1, "index": 0}, {"tool": "submit"}]
        )
        root = self.root / "draft"
        with patch.object(explore, "attempt", side_effect=damage):
            _, program = session.draft(
                {
                    "brief": "Keep both lower cavities accessible.",
                    "bounds": BOUNDS,
                    "parameters": {},
                },
                root,
                lambda _: next(actions),
                "offline",
                3,
            )
        row = loads((root / "turn-1/observation.json").read_bytes())
        self.assertEqual(row["frontier"], [0])
        self.assertEqual(row["candidates"][0]["floor_order"], [[0, 2, 1]])
        self.assertEqual(row["candidates"][0]["objectives"]["peak_tool_changes"], 1)
        self.assertIsNone(program)
        self.assertEqual(
            loads((root / "turn-2/observation.json").read_bytes())["status"],
            "unverified",
        )

    def test_multiple_mouths_unmodeled_cuts_and_bad_contracts(self):
        for cuts in (
            (SEAT, SLOT),
            (MOUTH, SEAT, SLOT, ["z", 2, 2, -1, 18, 1]),
            (MOUTH,),
        ):
            self.assertEqual(screen(*cuts)["status"], "unverified")
        with patch.object(session, "attempt") as worker:
            for change in ({"staged": False}, {"stepped": True}, {"cavity_tree": 1}):
                with self.assertRaises(ValueError):
                    screen(MOUTH, SEAT, SLOT, **change)
            worker.assert_not_called()
