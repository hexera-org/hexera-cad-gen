import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import critic
from ops import review_control, review_limits
from ops import review_trials as trials


class ReviewTrialsTests(unittest.TestCase):
    def test_deviation_sets_are_bounded(self):
        cases = list(review_limits.deviations([0.2, 0.5, 0.8, 1.5]))
        self.assertEqual(len(cases), 28)
        self.assertEqual(sum(c[2] == "keep" for c in cases), 4)
        self.assertEqual(sum(c[2] == "blocked" for c in cases), 8)
        for sizes in ([], [0.2, 0.2], [0], [float("nan")], [5]):
            with self.assertRaises(ValueError):
                review_limits.run(None, None, sizes)

    def test_scripted_control_requests_new_pixels_and_repairs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = root / "private.json"
            task.write_text("{}")
            script = Path(review_control.__file__).resolve()
            reviewer = critic.Reviewer(script, task, [])
            row = trials.loop_case(root / "repair", "flange", 1, reviewer)
            self.assertEqual(row["first_decision"]["code"], "missing")
            self.assertEqual(row["review_calls"], 4)
            self.assertEqual(row["status"], "passed_checks")
            self.assertIsNotNone(row["repair_audit_id"])
        self.assertEqual(
            review_control.inspect({"brief": "Other part"}), {"verdict": "unverified"}
        )

    def test_reviewer_denominators_and_coverage_blocks(self):
        rows = [
            {"expected": expected, "status": status, "calls": 1, "decision": reply}
            for expected, status, reply in [
                (
                    "missing",
                    "insufficient_visibility",
                    {"verdict": "no_issue_observed"},
                ),
                ("keep", "suspected", {"verdict": "suspected", "code": "missing"}),
                ("blocked", "suspected", {"verdict": "suspected", "code": "missing"}),
                ("misplaced", "unverified", {}),
                ("wrong_size", "unverified", {"verdict": "unverified"}),
                ("keep", "no_issue_observed", {"verdict": "no_issue_observed"}),
            ]
        ]
        self.assertEqual(
            trials.reviewer_summary(rows),
            {
                "cases": 6,
                "defects": 4,
                "controls": 2,
                "correct_controls": 1,
                "detected": 1,
                "correct_code": 0,
                "missed": 1,
                "false_alarms": 1,
                "coverage_blocks": 1,
                "calls": 6,
                "abstained": 1,
                "unavailable": 1,
            },
        )

    def test_missing_or_unsafe_correction_rejected(self):
        answers = {k: ["keep"] * 4 for k in trials.parts()}
        self.assertEqual(trials.predictions(answers), answers)
        for reply in (
            "missing",
            {"code": "missing", "cut": ["box", 0]},
            {"code": "other", "cut": ["z", 1, 2, 3, 4, "$radius"]},
        ):
            with self.assertRaises(ValueError):
                trials.predictions({**answers, "fork": [reply] * 4})
        with self.assertRaises(ValueError):
            trials.predictions({"fork": ["keep"] * 4})

    def test_displaced_and_local_material(self):
        part = trials.parts()["flange"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = trials.build(part, None, root / "part")
            target = trials.build(part, part["cuts"][0], root / "nominal")
            self.assertEqual(
                trials.repair(
                    part, ["z", 90, 90, -1, 10, 3], root / "invalid", original, target
                ),
                (None, None),
            )
            wrong = trials.build(part, ["z", -12, -12, -1, 10, 3], root / "wrong")
            rule = {"windows": [part["window"]]}
            self.assertEqual(trials.delta(original, target, rule)["outside_mm3"], 0)
            self.assertGreater(trials.delta(original, wrong, rule)["outside_mm3"], 0)
            self.assertGreater(
                trials.delta(wrong, target, {})["symmetric_difference_mm3"], 0
            )
