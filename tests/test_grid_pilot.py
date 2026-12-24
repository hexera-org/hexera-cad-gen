import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.cad import history, session
from data_gen.strict import key, loads
from ops import grid_cases
from ops import grid_pilot as pilot


class GridPilotTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.rows = grid_cases.cases()
        self.send = self.enterContext(patch.object(pilot.astra_pilot, "metered"))

    def test_two_independent_axes_and_distinct_drafts(self):
        self.assertEqual(len(self.rows), 18)
        self.assertEqual(len({key(r["draft"]) for r in self.rows}), 18)
        for row in self.rows:
            self.assertEqual(len(pilot.grid(row)), 4)
            for values in pilot.grid(row):
                session.lower(row["reference"], values, require_all=True)
                session.lower(row["draft"], values)

    def test_build_prompts_exclude_drafts_and_withheld_settings(self):
        rows, bodies, plan = pilot.prepare(generate=True)
        self.assertEqual(plan["limits"]["calls"], 6)
        for row, body in zip(rows, bodies, strict=True):
            public = loads(
                body["input"].removeprefix("Build from this public JSON brief: ")
            )
            self.assertEqual(set(public), {"brief", "bounds", "parameters"})
            self.assertEqual(public, row["public"])
            extended = pilot.expanded(row)
            self.assertEqual(len(pilot.grid(extended)), 9)
            self.assertEqual(len(pilot.grid(row)), 4)
            for name, level in row["hidden"].items():
                self.assertNotIn(level, public["parameters"][name])
            with self.assertRaises(ValueError):
                pilot.candidate(row, {"tool": "submit"})
            self.assertEqual(
                pilot.candidate(row, {"tool": "build", "program": row["reference"]}),
                row["reference"],
            )
        self.send.assert_not_called()

    def test_correct_public_grid_can_fail_withheld_dimensions(self):
        row = next(r for r in grid_cases.generation() if r["family"] == "slide")
        program = deepcopy(row["reference"])
        program[-1]["shape"][3] = "=floor+(floor-4)*(floor-7)/2"
        result = pilot.evaluate(row, {"tool": "build", "program": program})
        self.assertFalse(result["passed"])
        self.assertEqual(sum(s["withheld"] for s in result["settings"]), 5)
        self.assertEqual(sum(s["status"] == "fail" for s in result["settings"]), 3)
        self.assertTrue(
            all(s["status"] == "pass" or s["withheld"] for s in result["settings"])
        )

    def test_author_sees_only_public_inputs(self):
        row = self.rows[0]
        body = pilot._prepare(row)
        text, image, prompt = body["input"][0]["content"]
        self.assertEqual(
            loads(text["text"]),
            {
                **row["public"],
                "program": row["draft"],
                "columns": ["top", "bottom", "upper_front_right"],
            },
        )
        self.assertIn("JSON", prompt["text"])
        self.assertTrue(image["image_url"].startswith("data:image/png;base64,"))
        self.assertFalse(body["tools"] or body["store"])
        self.send.assert_not_called()

    def test_nominal_only_fix_is_not_a_grid_fix(self):
        row = next(
            r for r in self.rows if r["family"] == "rail" and r["kind"] == "latent"
        )
        self.assertEqual(
            [v == 0 for v in pilot._baseline(row)], [True, True, False, False]
        )

    def test_consent_precedes_reconstruction(self):
        for flag, cents in [(False, 200), (1, 200), (True, 250), (True, 200.0)]:
            with self.assertRaises(ValueError):
                pilot.run(self.root, consent=flag, cents=cents)
        self.send.assert_not_called()

    def test_changed_plan_stops_before_network(self):
        ledger.durable(self.root / "plan.json", {})
        ledger.durable(self.root / "baseline.json", [])
        with (
            patch.object(pilot, "prepare", return_value=([], [], {})),
            self.assertRaises(ValueError),
        ):
            pilot.run(self.root, consent=True, cents=200)
        self.send.assert_not_called()

    def test_replacements_and_duplicate_edits_rejected(self):
        row = self.rows[0]
        change = row["reference"][-1]
        for action in (
            {"tool": "build", "program": row["reference"]},
            {"tool": "edit", "steps": [change, change]},
            {"tool": "submit", "steps": []},
        ):
            with self.assertRaises(ValueError):
                pilot.candidate(row, action)

    def test_correct_formula_replays_and_wrong_formula_fails_off_nominal(self):
        row = next(
            r for r in self.rows if r["family"] == "slide" and r["kind"] == "latent"
        )
        missed = pilot.evaluate(row, {"tool": "submit"})
        self.assertFalse(missed["passed"])
        self.assertEqual(
            [s["status"] for s in missed["settings"]], ["pass", "fail", "pass", "fail"]
        )
        fixed = pilot.evaluate(
            row, {"tool": "edit", "steps": [row["reference"][-1]]}, models=self.root
        )
        self.assertTrue(fixed["passed"] and fixed["replayed"])
        recovered = history.recover(self.root / "slide-latent.step", replay=True)
        self.assertEqual(recovered["history"]["source"]["program"], row["reference"])
        self.assertTrue(all(s["outside_mm3"] == 0 for s in fixed["settings"]))
        self.send.assert_not_called()

    def test_controls_must_not_be_rewritten(self):
        row = next(
            r for r in self.rows if r["family"] == "fork" and r["kind"] == "control"
        )
        longer = {
            "id": "cross",
            "op": "cut",
            "shape": ["y", "=60-inset", -1, 19, 40, "$pin"],
        }
        with (
            patch.object(pilot, "_setting", return_value={"status": "pass"}),
            patch.object(pilot, "_replay", return_value=True),
        ):
            self.assertFalse(
                pilot.evaluate(row, {"tool": "edit", "steps": [longer]})["passed"]
            )
            self.assertTrue(pilot.evaluate(row, {"tool": "submit"})["passed"])
        self.assertFalse(pilot.evaluate(row, None)["passed"])

    def test_unfinished_or_changed_actions_cannot_be_scored(self):
        folder = self.root / "inference"
        folder.mkdir(mode=0o700)
        plan = {"limits": pilot.astra_pilot.LIMITS}
        state = {
            "plan": key(plan),
            "limits": plan["limits"],
            "calls": [],
            "result": None,
        }
        with patch.object(pilot, "_load", return_value=([self.rows[0]], [], plan, [])):
            for calls in ([], [{"action": None}]):
                ledger.checkpoint(folder / "ledger.json", {**state, "calls": calls})
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    pilot.score(self.root)
        self.assertFalse((self.root / "score.json").exists())
        self.send.assert_not_called()

    def test_score_replay_cannot_overwrite_different_results(self):
        plan = {"schema": "grid-repair/1"}
        result = pilot.evaluate(self.rows[0], None)
        report = pilot._report(
            self.root, [self.rows[0]], plan, [[0, 1, 2, 3]], [{}], [result]
        )
        self.assertEqual(
            (report["settings"], report["invalid_outputs"], report["after"]), (4, 1, 0)
        )
        before = (self.root / "score.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "disagrees"):
            pilot._report(
                self.root,
                [self.rows[0]],
                plan,
                [[0, 1, 2, 3]],
                [{"changed": True}],
                [result],
            )
        self.assertEqual(before, (self.root / "score.json").read_bytes())
