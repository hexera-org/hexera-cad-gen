import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import discovery, explore, session, stepped
from data_gen.run import attempt
from data_gen.strict import loads

from .test_integrity import features, probe
from .test_redesign import EXAMPLES

EXAMPLE = loads((EXAMPLES / "stepped-pocket.json").read_bytes())
BOUNDS = EXAMPLE["bounds"]
BLANK, MOUTH, SEAT = [s["shape"] for s in EXAMPLE["program"]]
NARROW = ["box", 4, 5, 6, 32, 22, 7]
QUERY = EXAMPLE["discover_access"]
UPPER, LOWER = QUERY["tools"]
PUBLIC = {
    "bounds": BOUNDS,
    "parameters": {},
    "brief": "Protect both floor heights and the lower seat.",
}


def screen(*cuts, **options):
    return probe([BLANK, *cuts], BOUNDS, discover_access={**QUERY, **options})[
        "discovery"
    ]


def request():
    return {
        "tool": "redesign",
        "id": "feature_1",
        "discover_access": QUERY,
        "regions": [
            {"id": "base", "expect": "material", "shape": ["box", 0, 0, 0, 40, 32, 3]},
            {"id": "seat", "expect": "void", "shape": ["box", 12, 10, 3, 16, 12, 9]},
        ],
        "change_windows": [["box", 3, 4, 6, 34, 24, 6]],
    }


class SteppedTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_step_recognition_does_not_depend_on_feature_order(self):
        for cuts in ((MOUTH, SEAT), (SEAT, MOUTH)):
            report = screen(*cuts)
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["projected_stock_mm3"], 5184)
            a, b = report["plan"]
            self.assertEqual(
                [l["floor_area_mm2"] for l in report["levels"]], [576, 192]
            )
            self.assertEqual([a["tool_index"], b["tool_index"]], [0, 1])
            self.assertAlmostEqual(a["fraction"], 1 - (4 - math.pi) * 4 / 576)
            self.assertAlmostEqual(b["fraction"], 1 - (4 - math.pi) / 192)
            self.assertAlmostEqual(a["residual_mm3"], 576 + 24 * (4 - math.pi))
            self.assertAlmostEqual(b["residual_mm3"], 27 * (4 - math.pi))
            self.assertAlmostEqual(
                a["new_mm3"] + b["new_mm3"] + b["residual_mm3"], 5184
            )
            self.assertAlmostEqual(b["holder_margins"][0]["clearance_mm"], 0.25)
            self.assertEqual(
                probe([BLANK, *cuts], BOUNDS, billet_milling=report["suggested"])[
                    "status"
                ],
                "pass",
            )

    def test_holder_clear_at_center_but_not_across_whole_cut(self):
        row = screen(NARROW, SEAT)
        self.assertEqual(row["status"], "fail")
        self.assertEqual(row["levels"][1]["trials"][1]["status"], "pass")
        self.assertEqual(row["defect"]["holder_level"], 0)
        self.assertAlmostEqual(row["defect"]["clearance_mm"], -0.75)
        self.assertNotIn("suggested", row)

    def test_corner_stock_can_block_a_deeper_stage(self):
        # 1.5 mm side gaps suffice for a 2.45 mm padded holder with a 1 mm
        # tool, but not in the corners left by the earlier 5 mm cutter.
        seat = ["box", 5.5, 5.5, 3, 16, 12, 10]
        small = {**LOWER, "holder_radius_mm": 2.2}
        large = {**UPPER, "cutter_radius_mm": 5}
        opts = {"maximum_residual_mm3": 140, "minimum_floor_fraction": 0.95}
        row = screen(MOUTH, seat, tools=[large, small], **opts)
        self.assertEqual(row["status"], "fail")
        self.assertLess(row["defect"]["clearance_mm"], 0)
        row = screen(MOUTH, seat, tools=[large, small, UPPER], **opts)
        self.assertEqual([s["tool_index"] for s in row["plan"]], [2, 1])

    def test_multiple_shoulders_and_binding_limits(self):
        top = ["box", 2, 2, 9, 36, 28, 4]
        row = screen(top, MOUTH, SEAT, maximum_residual_mm3=40)
        self.assertEqual(row["floor_count"], 3)
        self.assertEqual(row["summary"]["tool_changes"], 0)
        self.assertEqual([p["thickness_mm"] for p in row["plan"]], [3, 3, 3])
        self.assertEqual([m["level"] for m in row["plan"][-1]["holder_margins"]], [0])
        for change in ({"maximum_residual_mm3": 23}, {"minimum_floor_fraction": 0.997}):
            self.assertEqual(screen(MOUTH, SEAT, **change)["status"], "fail")

    def test_repair_widens_only_mouth_and_verifies_differences(self):
        base = features(BLANK, NARROW, SEAT)
        program, row = session.act(request(), base, PUBLIC, self.root)
        self.assertEqual(row["selected"], 1)
        self.assertEqual(program[1]["shape"], ["box", 4, 4.2, 6, 32, 23.6, 7])
        self.assertEqual(program[-1], base[-1])
        _, first, second, third = row["trials"]
        self.assertAlmostEqual(first["score"][0], 307.2)
        self.assertAlmostEqual(second["score"][0], 384)
        self.assertEqual(first["settings"][0]["added_mm3"], 0)
        self.assertEqual(third["failed"], ["change_windows"])
        self.assertAlmostEqual(third["settings"][0]["outside_mm3"], 96)

    def test_four_levels_check_all_intersected_holder_layers(self):
        top = ["box", 1, 1, 10, 38, 30, 3]
        second = ["box", 2, 2, 8, 36, 28, 5]
        row = screen(
            top,
            second,
            MOUTH,
            SEAT,
            minimum_floor_fraction=0.95,
            maximum_residual_mm3=40,
        )
        self.assertEqual(row["floor_count"], 4)
        self.assertEqual(
            [m["level"] for m in row["plan"][-1]["holder_margins"]], [0, 1]
        )
        self.assertAlmostEqual(row["summary"]["residual_mm3"], (4 - math.pi) * 36)

    def test_residual_only_failure_cannot_trigger_mouth_edit(self):
        q = request()
        q["discover_access"] = {**QUERY, "maximum_residual_mm3": 23}
        base = features(BLANK, MOUTH, SEAT)
        program, row = session.act(q, base, PUBLIC, self.root)
        self.assertEqual(base, program)
        self.assertTrue(row["no_proposal"])
        self.assertGreater(
            row["trials"][0]["settings"][0]["defect"]["residual_mm3"], 23
        )

    def test_slimmer_holder_keeps_design_without_dispatching_edits(self):
        base = features(BLANK, NARROW, SEAT)
        q = request()
        q["discover_access"] = {
            **QUERY,
            "tools": [UPPER, LOWER, {**LOWER, "holder_radius_mm": 5.5}],
        }
        with patch.object(stepped, "widen") as widen:
            program, row = session.act(q, base, PUBLIC, self.root)
        widen.assert_not_called()
        self.assertEqual(program, base)
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["trials"][0]["settings"][0]["plan"][1]["tool_index"], 2)

    def test_later_setting_drives_formula_preserving_repair(self):
        mouth = ["box", 4, "$inset", 6, 32, "=32-2*inset", 7]
        q = request()
        q["change_windows"] = [["box", 3, 2, 6, 34, 28, 6]]
        program, row = session.act(
            q,
            features(BLANK, mouth, SEAT),
            {**PUBLIC, "parameters": {"inset": [4, 4.5, 5]}},
            self.root,
        )
        self.assertEqual(row["selected"], 1)
        self.assertIn("inset", program[1]["shape"][2])
        self.assertIn("inset", program[1]["shape"][5])
        self.assertEqual(len(row["trials"][1]["settings"]), 3)
        self.assertEqual(row["trials"][0]["settings"][0]["status"], "pass")

    def test_promotion_needs_all_layer_and_entry_evidence(self):
        def damage(case, folder, *args, **kwargs):
            row = attempt(case, folder, *args, **kwargs)
            if folder.name == "turn-2":
                del row["discovery"]["levels"][1]["trials"][1]["entry_check"]
            return row

        comparison = {
            "tool": "explore",
            "programs": [features(BLANK, m, SEAT) for m in (NARROW, MOUTH)],
            "regions": request()["regions"],
            "discover_access": QUERY,
        }
        actions = iter(
            [comparison, {"tool": "promote", "turn": 1, "index": 1}, {"tool": "submit"}]
        )
        root = self.root / "draft"
        with patch.object(explore, "attempt", side_effect=damage):
            _, program = session.draft(
                PUBLIC, root, lambda _: next(actions), "offline", 3
            )
        self.assertIsNone(program)
        self.assertEqual(
            loads((root / "turn-1/observation.json").read_bytes())["frontier"], [1]
        )
        self.assertEqual(
            loads((root / "turn-2/observation.json").read_bytes())["status"],
            "unverified",
        )

    def test_damaged_partition_rejected(self):
        case = {
            "id": "stack",
            "spec": {"bounds": BOUNDS, "regions": []},
            "steps": EXAMPLE["program"],
            "values": {},
            "discover_access": QUERY,
        }
        raw = attempt(case, self.root, 30, preview=True)["discovery"]
        for fault in (
            "depth",
            "area",
            "stock",
            "trial",
            "holder",
            "missing",
            "tool",
            "faces",
        ):
            data = deepcopy(raw)
            level = data["levels"][1]
            if fault == "depth":
                level["depth_mm"] += 0.01
            elif fault == "area":
                level["floor_area_mm2"] += 0.01
            elif fault == "stock":
                data["layer_obstructions_mm3"][0] = 0.01
            elif fault == "trial":
                level["trials"][1]["residual_mm3"] += 1
            elif fault == "tool":
                level["trials"][1]["tool"]["stickout_mm"] += 0.25
            elif fault == "faces":
                data["faces"] -= 1
            elif fault == "holder":
                del level["trials"][1]["entry_check"]["targets"]["entry"]["routes"][
                    "zmax"
                ]["segments"]["holder"]
            else:
                data["levels"].pop()
            result = discovery.feedback(
                data, QUERY["tools"], BOUNDS, case["steps"], query=QUERY
            )
            self.assertEqual(result["status"], "unverified", fault)
            self.assertNotIn("plan", result)

    def test_reject_unsupported_or_ambiguous_geometry(self):
        for cuts in (
            (MOUTH,),
            (MOUTH, ["box", 12, 10, 3, 16, 12, 2]),
            (MOUTH, SEAT, ["z", 2, 2, -1, 14, 1]),
        ):
            self.assertEqual(screen(*cuts)["status"], "unverified")
        with patch.object(session, "attempt") as worker:
            for change in ({"staged": False}, {"stepped": 1}):
                with self.assertRaises(ValueError):
                    screen(MOUTH, SEAT, **change)
            worker.assert_not_called()
