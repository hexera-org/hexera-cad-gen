import json
import unittest
from pathlib import Path

from evaluate import audit, evaluate, features, fit_predict


class Evaluation(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent / "data" / "batch1.jsonl"
        self.rows = [json.loads(line) for line in path.read_text().splitlines()]

    def test_complete_pairs(self):
        result = evaluate(self.rows)
        self.assertEqual(result["eligible_groups"], 12)
        self.assertEqual(result["mean_regret"]["oracle"], 0)
        self.assertEqual(len(result["folds"]), 12)
        self.assertEqual(len({g["family"] for g in result["folds"]}), 6)

    def test_no_holdout_label_access(self):
        groups = audit(self.rows)
        holdout = groups["strap", 3.0]
        train = [r for r in self.rows if r["family"] != "strap"]
        bare = {
            a: {k: row[k] for k in ("action", "state", "setup")}
            for a, row in holdout.items()
        }
        self.assertEqual(features(bare["keep"]), features(holdout["keep"]))
        self.assertEqual(fit_predict(train, bare), fit_predict(train, holdout))

    def test_corrupt_groups_rejected(self):
        for rows in (self.rows[1:], self.rows + self.rows[:1]):
            with self.assertRaises(ValueError):
                audit(rows)
        self.rows[0]["setup"]["size"] = 0.1
        with self.assertRaises(ValueError):
            audit(self.rows)

    def test_nonfinite_rejected(self):
        self.rows[1]["physics"]["energy_nmm"] = float("nan")
        with self.assertRaises(ValueError):
            audit(self.rows)

    def test_impossible_physics_and_moment_imbalance(self):
        for name, value in [
            ("relative_residual", -1),
            ("relative_imbalance", False),
            ("relative_moment_imbalance", 1e-3),
            ("max_displacement_mm", 0),
        ]:
            original = self.rows[1]["physics"]
            self.rows[1]["physics"] = {**original, name: value}
            with self.subTest(name=name), self.assertRaises(ValueError):
                audit(self.rows)
            self.rows[1]["physics"] = original

    def test_failure_is_missing_evidence_not_zero_cost(self):
        self.rows[0].update(
            status="mesh_error", error="unit test", mesh=None, physics=None
        )
        report = evaluate(self.rows)
        self.assertEqual(report["eligible_groups"], 11)
        self.assertEqual(report["excluded"], [["strap", 3.0]])
        self.assertEqual(report["status_counts"]["mesh_error"], 1)
