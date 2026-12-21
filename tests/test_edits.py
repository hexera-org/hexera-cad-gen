import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import edits, session
from data_gen.strict import key, loads

from .test_session import HOLE, STOCK, TASK

RULE = {"windows": [["z", 15, 10, 0, 6, 4]], "mode": "remove", "minimum_change_mm3": 1}


class EditChecks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def part(self, name, x):
        work = self.root / name
        work.mkdir()
        row = session.measure(
            [STOCK, {**HOLE, "shape": ["z", x, 10, -1, 8, 2]}],
            TASK["public"]["bounds"],
            {},
            [],
            work,
        )
        self.assertEqual(row["status"], "pass")
        return work / "preview" / "part.step"

    def submit(self, task, program):
        actions = iter([{"tool": "build", "program": program}, {"tool": "submit"}])
        return session.run(
            task, self.root / "run", lambda _: next(actions), "scripted", 2
        )

    def test_equal_volume_does_not_cancel_and_both_windows_can_be_required(self):
        a = self.part("a", 6)
        b = self.part("b", 24)
        left = ["box", 2, 6, 0, 8, 8, 6]
        right = ["box", 20, 6, 0, 8, 8, 6]
        row = edits.compare_files(a, b, {"windows": [left]})
        self.assertEqual(row["status"], "fail")
        self.assertAlmostEqual(row["outside_mm3"], 24 * math.pi)
        self.assertAlmostEqual(row["removed"]["largest_centroid_mm"][0], 24)
        self.assertAlmostEqual(row["symmetric_difference_mm3"], 48 * math.pi)
        self.assertEqual(
            edits.compare_files(a, b, {"windows": [left, right]})["status"], "pass"
        )
        for mode in ("add", "remove"):
            self.assertEqual(
                edits.compare_files(a, b, {"mode": mode})["status"], "fail"
            )
        identical = edits.compare_files(a, a, {"minimum_change_mm3": 0.001})
        self.assertEqual(identical["status"], "fail")
        self.assertEqual(identical["iou"], 1)

    def test_near_coincident_cut_cannot_claim_a_false_match(self):
        a = self.part("base", 15)
        b = self.part("tiny", 15 + 1e-7)
        report = edits.compare_files(a, b, {"windows": [["box", 0, 0, 0, 2, 2, 2]]})
        self.assertIn(report["status"], ("fail", "unverified"))

    def test_locality_requires_exterior_identity_and_conservative_change(self):
        left, right = self.part("left", 6), self.part("right", 24)
        rule = {"proof": "locality", "windows": [["box", 2, 6, 0, 8, 8, 6]]}
        leak = edits.compare_files(left, right, rule)
        self.assertEqual(leak["status"], "fail")
        self.assertAlmostEqual(leak["outside_mm3"], 24 * math.pi)
        rule["windows"].append(["box", 20, 6, 0, 8, 8, 6])
        report = edits.compare_files(left, right, rule)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["change_lower_bound_mm3"], 0)
        self.assertNotIn("iou", report)
        self.assertNotIn("symmetric_difference_mm3", report)
        self.assertEqual(
            edits.compare_files(left, right, {**rule, "minimum_change_mm3": 0.01})[
                "status"
            ],
            "unverified",
        )
        report["before"]["outside"][1] += 1
        with self.assertRaises(ValueError):
            edits._validate(report, edits.policy(rule))

    def test_incomplete_pass_is_not_a_certificate(self):
        task = {**TASK, "private": {**TASK["private"], "edit_scopes": {"radius": RULE}}}
        with patch("data_gen.cad.edits.compare", return_value={"status": "pass"}):
            result = self.submit(task, [STOCK, HOLE])
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "run/model.step").exists())

    def test_declared_bore_edit_must_not_move_unrelated_hole(self):
        task = {**TASK, "private": {**TASK["private"], "edit_scopes": {"radius": RULE}}}
        other = {
            "id": "unrelated",
            "op": "cut",
            "shape": ["z", "=radius+2", 4, -1, 8, 1],
        }
        result = self.submit(task, [STOCK, HOLE, other])
        root = self.root / "run"
        self.assertEqual(result["status"], "rejected")
        for i in (0, 1):
            self.assertEqual(
                loads((root / f"check-{i}" / "report.json").read_bytes())["status"],
                "pass",
            )
        (report,) = loads((root / "edit-checks.json").read_bytes())
        self.assertGreater(report["outside_mm3"], 0)
        self.assertGreater(report["added"]["volume_mm3"], 0)
        self.assertFalse((root / "model.step").exists())

    def test_compare_every_context_and_keep_scopes_private(self):
        task = {
            **TASK,
            "public": {
                **TASK["public"],
                "parameters": {"radius": [2, 3], "offset": [4, 6]},
            },
            "private": {**TASK["private"], "edit_scopes": {"radius": RULE}},
        }
        other = {"id": "outlet", "op": "cut", "shape": ["z", "$offset", 4, -1, 8, 1]}
        result = self.submit(task, [STOCK, HOLE, other])
        root = self.root / "run"
        self.assertEqual(result["status"], "passed_checks")
        reports = loads((root / "edit-checks.json").read_bytes())
        self.assertEqual(
            [(r["from_case"], r["to_case"]) for r in reports], [(0, 2), (1, 3)]
        )
        self.assertEqual(
            loads((root / "evidence.json").read_bytes())["edit_checks_id"], key(reports)
        )
        for row in reports:
            self.assertEqual(row["outside_mm3"], 0)
            self.assertAlmostEqual(row["removed"]["volume_mm3"], 30 * math.pi)
        for filename in ["model.step.json", "turn-2/request.json", "check-0/case.json"]:
            self.assertNotIn("edit_scopes", (root / filename).read_text())

    def test_missing_comparison_evidence_blocks_release(self):
        task = {**TASK, "private": {**TASK["private"], "edit_scopes": {"radius": RULE}}}
        with patch("data_gen.cad.edits.compare", side_effect=OSError):
            result = self.submit(task, [STOCK, HOLE])
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "run/model.step").exists())

    def test_invalid_scopes(self):
        for rule in (
            {},
            {"windows": []},
            {**RULE, "mode": "unknown"},
            {**RULE, "proof": "locality"},
            {**RULE, "proof": "other"},
            {"proof": "locality"},
            {**RULE, "windows": RULE["windows"] * 17},
            {**RULE, "minimum_change_mm3": True},
            {**RULE, "windows": [["box", 0, 0, 0, -1, 1, 1]]},
        ):
            with self.assertRaises(ValueError):
                edits.contracts({"radius": rule}, TASK["public"]["parameters"])
        with self.assertRaises(ValueError):
            edits.contracts({"unknown": RULE}, TASK["public"]["parameters"])
