import math
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import edits, session
from data_gen.strict import loads

from .test_discovery import SHORT, discover
from .test_milling import SEAT, TOOL
from .test_session import STOCK, TASK

PUBLIC = {**TASK["public"], "parameters": {}}
BASE = [STOCK, {"id": "seat", "op": "cut", "shape": SEAT}]
KEEP = {"id": "keep", "expect": "material", "shape": ["ring_z", 15, 10, 1, 3, 4, 7]}
ACCESS = {"access": [{**TOOL, **SHORT}]}


def relief(radius, start=5):
    return {"id": "entry", "op": "cut", "shape": ["z", 15, 10, start, 3, radius]}


def action(*patches):
    return {
        "tool": "repair",
        "regions": [KEEP],
        "patches": list(patches),
        "billet_milling": ACCESS,
        "removal_windows": [["z", 15, 10, 4, 2, 7]],
    }


class ReliefTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_minimum_verified_removal_beats_first_pass(self):
        program, row = session.act(
            action([relief(6)], [relief(5.25)], [relief(5.5)]), BASE, PUBLIC, self.root
        )
        self.assertEqual(program, BASE + [relief(5.25)])
        self.assertEqual(row["selected"], 2)
        for index, radius in enumerate((6, 5.25, 5.5), 1):
            trial = row["trials"][index]
            self.assertTrue(trial["eligible"])
            self.assertAlmostEqual(trial["removed_mm3"][0], math.pi * (radius**2 - 9))
            report = loads(
                (self.root / f"branch-{index}/setting-0/difference.json").read_bytes()
            )
            self.assertEqual(report["outside_mm3"], 0)
            self.assertEqual(report["added"]["volume_mm3"], 0)

    def test_unrelated_cut_or_added_material_veto_even_if_gauges_pass(self):
        leak = {"id": "leak", "op": "cut", "shape": ["z", 4, 4, -1, 8, 1]}
        narrower = {**BASE[1], "shape": ["z", 15, 10, 1, 6, 2.5]}
        program, row = session.act(
            action([relief(5.25), leak], [narrower, relief(5.25)]),
            BASE,
            PUBLIC,
            self.root,
        )
        self.assertEqual(program, BASE)
        self.assertEqual(row["selected"], 0)
        for i in (1, 2):
            self.assertEqual(row["trials"][i]["removal_status"], "fail")
            self.assertGreater(
                row["trials"][i]["outside_mm3" if i == 1 else "added_mm3"], 0
            )
            folder = self.root / f"branch-{i}/setting-0"
            self.assertEqual(
                loads((folder / "preview/report.json").read_bytes())["status"], "pass"
            )
            diff = loads((folder / "difference.json").read_bytes())
            self.assertGreater(
                diff["outside_mm3"] if i == 1 else diff["added"]["volume_mm3"], 0
            )

    def test_nominal_win_loses_on_worst_setting(self):
        public = {**PUBLIC, "parameters": {"size": [3, 3.5]}}
        base = [STOCK, {**BASE[1], "shape": ["z", 15, 10, 1, 6, "$size"]}]
        first = relief("=5.25+2*(size-3)")
        second = relief(5.6)
        program, row = session.act(action([first], [second]), base, public, self.root)
        a, b = [t["removed_mm3"] for t in row["trials"][1:]]
        self.assertLess(a[0], b[0])
        self.assertGreater(max(a), max(b))
        self.assertEqual(program, base + [second])

    def test_tool_specific_proposals_rank_by_overlap(self):
        row = discover(SEAT, tools=[{**SHORT, "stickout_mm": 3.25}, SHORT])
        smaller, larger = row["relief_options"]
        self.assertEqual([smaller["tool_index"], larger["tool_index"]], [1, 0])
        self.assertAlmostEqual(
            smaller["estimated_removal_mm3"] * 2, larger["estimated_removal_mm3"]
        )
        self.assertEqual(row["repair_trial"], smaller["trial"])
        trial = row["repair_trial"]
        self.assertEqual(trial["removal_windows"], [trial["patches"][0][0]["shape"]])
        _, result = session.act(
            {"tool": "repair", "regions": [KEEP], **trial}, BASE, PUBLIC, self.root
        )
        self.assertEqual(result["selected"], 1)
        self.assertAlmostEqual(
            result["trials"][1]["removed_mm3"][0], smaller["estimated_removal_mm3"]
        )

    def test_timeout_or_corrupt_comparison_does_not_promote(self):
        with patch.object(
            edits,
            "compare",
            side_effect=[
                subprocess.TimeoutExpired("/private/path", 30),
                {"status": "pass"},
            ],
        ):
            program, row = session.act(
                action([relief(6)], [relief(5.25)]), BASE, PUBLIC, self.root
            )
        self.assertEqual(program, BASE)
        self.assertTrue(
            all(t["removal_status"] == "unverified" for t in row["trials"][1:])
        )
        self.assertNotIn("private", str(row))

    def test_changed_preview_prevents_comparison(self):
        original = session.measure

        def corrupt(*args, **kwargs):
            row = original(*args, **kwargs)
            if args[4].parent.name == "branch-1":
                with (args[4] / "preview/part.step").open("ab") as f:
                    f.write(b"changed")
            return row

        with (
            patch.object(session, "measure", side_effect=corrupt),
            patch.object(edits, "compare") as compare,
        ):
            program, row = session.act(action([relief(5.25)]), BASE, PUBLIC, self.root)
        self.assertEqual(program, BASE)
        self.assertEqual(row["selected"], 0)
        compare.assert_not_called()

    def test_malformed_policies_and_missing_access_fail_before_cad(self):
        request = action([relief(5.25)])
        with patch.object(session, "measure") as worker:
            for change in (
                {"removal_windows": []},
                {"removal_windows": [["box", 0, 0, 0, 1, 1, "$size"]]},
                {"billet_milling": {}},
                {"billet_milling": None},
                {"billet_milling": []},
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    session.act({**request, **change}, BASE, PUBLIC, self.root)
            worker.assert_not_called()
