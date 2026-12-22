import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import discovery, session
from data_gen.isolation import ROOT
from data_gen.strict import loads

from .test_integrity import PLATE, probe
from .test_milling import SEALED, SEAT, TOOL
from .test_session import HOLE, STOCK, TASK

LONG = {**{k: TOOL[k] for k in discovery.TOOL}, "stickout_mm": 7}
SHORT = {**LONG, "stickout_mm": 4.25}


def discover(*cuts, tools=(LONG,)):
    return probe([PLATE, *cuts], discover_access={"tools": list(tools)})["discovery"]


class DiscoveryTests(unittest.TestCase):
    def test_mixed_features_minimize_tool_changes_and_recheck(self):
        data = loads((ROOT / "examples/discover-access.json").read_bytes())
        seat, pocket = [s["shape"] for s in data["program"][1:]]
        report = discover(seat, pocket, tools=data["discover_access"]["tools"])
        self.assertEqual(report["status"], "pass")
        bore, floor = report["features"]
        self.assertTrue(bore["cylindrical"] and floor["rectangular"])
        self.assertEqual([bore["tool_index"], floor["tool_index"]], [1, 1])
        self.assertAlmostEqual(bore["radius_limit_mm"], 3)
        self.assertAlmostEqual(floor["radius_limit_mm"], 4.5)
        self.assertAlmostEqual(
            bore["trials"][0]["zmax"]["holder_collision_mm3"],
            math.pi * (5.25**2 - 3**2),
        )
        self.assertEqual(floor["trials"][0]["zmax"]["status"], "pass")
        self.assertEqual(report["suggested"]["max_directions"], 1)
        self.assertEqual(
            probe([PLATE, seat, pocket], billet_milling=report["suggested"])["status"],
            "pass",
        )

    def test_through_bore_reaches_far_rim_and_shares_blind_side(self):
        through = ["z", 6, 10, -1, 8, 3]
        blind = ["z", 19, 10, -1, 6, 3]
        report = discover(through, blind)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["suggested"]["max_directions"], 1)
        self.assertTrue(all(f["side"] == "zmin" for f in report["features"]))
        hole = next(f for f in report["features"] if f["through"])
        self.assertEqual(hole["tips"]["zmin"][2], 6)
        self.assertEqual(hole["tips"]["zmax"][2], 0)
        self.assertEqual(
            discover(through, tools=[{**LONG, "stickout_mm": 6}])["status"], "fail"
        )

    def test_budget_unsupported_and_sealed_are_not_clear(self):
        self.assertEqual(discover()["status"], "unverified")
        self.assertEqual(discover(SEALED)["sealed_cavities"], 1)
        interrupted = discover(SEAT, ["box", 14, 3, 3, 2, 8, 5])
        self.assertEqual(interrupted["status"], "unverified")
        self.assertNotIn("suggested", interrupted)
        crowded = discover(
            *[["z", x, 8, -1, 8, 2] for x in (4, 10, 16, 22)], tools=[LONG] * 4
        )
        self.assertEqual(crowded["requested_routes"], 32)
        self.assertEqual(crowded["status"], "unverified")

    def test_oversized_cutter_cannot_get_holder_repair(self):
        row = discover(SEAT, tools=[{**SHORT, "cutter_radius_mm": 3.5}])
        self.assertEqual(row["status"], "fail")
        self.assertGreater(
            row["features"][0]["trials"][0]["zmax"]["cutter_collision_mm3"], 0
        )
        self.assertNotIn("repair_trial", row)

    def test_under_cut_and_incomplete_feedback_never_suggest_access(self):
        undercut = discover(["z", 15, 10, 1, 4, 4], ["z", 15, 10, 3, 4, 1])
        self.assertEqual(undercut["status"], "unverified")
        self.assertGreater(undercut["unsupported_cylinders"], 0)
        self.assertNotIn("suggested", undercut)
        for report in (
            {"status": "pass"},
            {"features": [], "total": 0},
            {"features": [{"tips": {"zmax": [1, 1, 1]}, "trials": [{}]}], "total": 1},
        ):
            self.assertEqual(
                discovery.feedback(report, [LONG], TASK["public"]["bounds"], [STOCK]),
                {"status": "unverified"},
            )

    def test_repaired_session_passes_fresh_private_tooling_and_keeps_history(self):
        program = [STOCK, {"id": "seat", "op": "cut", "shape": SEAT}]
        keep = {
            "id": "rim",
            "expect": "material",
            "shape": ["ring_z", 15, 10, 5, 1, 6, 8],
        }
        task = {
            **TASK,
            "public": {**TASK["public"], "parameters": {}},
            "private": {
                "regions": [
                    keep,
                    {
                        "id": "secret_floor",
                        "expect": "material",
                        "shape": ["z", 15, 10, 0, 1, 3],
                    },
                ],
                "billet_milling": {"access": [{**TOOL, **SHORT}]},
            },
        }

        def propose(request):
            self.assertNotIn("secret_floor", str(request))
            if not request["previous"]:
                return {
                    "tool": "build",
                    "program": program,
                    "discover_access": {"tools": [SHORT]},
                }
            if "discovery" in request["feedback"]:
                trial = request["feedback"]["discovery"]["repair_trial"]
                return {"tool": "repair", "regions": [keep], **trial}
            self.assertEqual(request["feedback"]["selected"], 1)
            return {"tool": "submit"}

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "draft"
            result = session.run(task, root, propose, "scripted", 3)
            self.assertEqual(result["status"], "passed_checks")
            self.assertTrue(result["history_verified"])
            self.assertNotIn(
                "discover_access", loads((root / "check-0/case.json").read_bytes())
            )
            self.assertEqual(
                loads((root / "revisions.json").read_bytes())["active_turn"], 2
            )

    def test_holder_relief_is_only_a_trial_and_protected_gauges_can_veto(self):
        original = [
            {**STOCK, "id": "relief_0"},
            {"id": "seat", "op": "cut", "shape": SEAT},
        ]
        public = {**TASK["public"], "parameters": {}}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            program, row = session.act(
                {"tool": "inspect", "discover_access": {"tools": [SHORT]}},
                original,
                public,
                root,
            )
            self.assertEqual(program, original)
            trial = row["discovery"]["repair_trial"]
            self.assertEqual(trial["patches"][0][0]["id"], "relief_1")
            for inner, selected in ((4, 0), (6, 1)):
                regions = [
                    {
                        "id": "keep",
                        "expect": "material",
                        "shape": ["ring_z", 15, 10, 5, 1, inner, 8],
                    }
                ]
                folder = root / str(inner)
                folder.mkdir()
                chosen, report = session.act(
                    {"tool": "repair", "regions": regions, **trial},
                    program,
                    public,
                    folder,
                )
                self.assertEqual(report["selected"], selected)
                self.assertEqual(len(chosen), 2 + selected)
                self.assertEqual(report["status"], "pass" if selected else "fail")
                if selected:
                    after = discover(SEAT, chosen[-1]["shape"], tools=[SHORT])
                    self.assertEqual(after["status"], "pass")
                    self.assertEqual(after["total"], 2)
                    self.assertEqual(
                        sum(f["annular_shoulder"] for f in after["features"]), 1
                    )
                    self.assertEqual(after["suggested"]["max_directions"], 1)

    def test_offset_island_does_not_become_a_counterbore(self):
        report = discover(SEAT, ["z", 15.5, 10, -1, 4, 1])
        self.assertEqual(report["status"], "unverified")
        self.assertNotIn("suggested", report)

    def test_discovery_is_public_preview_only_and_batch_safe(self):
        with self.assertRaises(ValueError):
            session.validate(
                {
                    **TASK,
                    "private": {
                        **TASK["private"],
                        "discover_access": {"tools": [LONG]},
                    },
                }
            )
        calls = [
            {
                "tool": "inspect",
                "values": {"radius": r},
                "discover_access": {"tools": [LONG]},
            }
            for r in (2, 3)
        ]
        with TemporaryDirectory() as tmp:
            _, report = session.act(
                {"tool": "batch", "calls": calls},
                [STOCK, HOLE],
                TASK["public"],
                Path(tmp),
            )
        self.assertEqual(
            [
                r["discovery"]["features"][0]["radius_limit_mm"]
                for r in report["results"]
            ],
            [2, 3],
        )
        self.assertNotIn("secret_witness", str(report))

    def test_invalid_inputs_stop_before_kernel(self):
        with patch.object(session, "attempt") as worker:
            for tools in (
                [],
                [LONG] * 5,
                None,
                [TOOL],
                [{**LONG, "cutter_radius_mm": True}],
                [{**SHORT, "holder_clearance_mm": 4.25}],
            ):
                with self.subTest(tools=tools), self.assertRaises(ValueError):
                    discover(SEAT, tools=tools if tools is not None else [None])
            worker.assert_not_called()
