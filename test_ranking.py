import random
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from forge.ranking import (
    DATA,
    evaluate,
    grade,
    predict,
    rank,
    read_cohort,
    split,
    target,
    vector,
)
from forge.strict import loads


class Ranking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.protocol = loads((DATA / "protocol-v7.json").read_bytes())
        cls.rows = read_cohort(DATA / "transitions-v6", cls.protocol)

    def test_grouped_replay_on_all_candidates(self):
        shuffled = self.rows.copy()
        random.Random(5432).shuffle(shuffled)
        report = evaluate(shuffled, self.protocol)
        self.assertEqual(report, loads((DATA / "ranking-v7.json").read_bytes()))
        self.assertEqual(sum(d["actions"] for d in report["decisions"]), 252)
        self.assertEqual(report["groups"], 24)
        self.assertEqual(sum(y["cad"] == "fail" for _, y, _ in shuffled), 63)
        for d in report["decisions"]:
            self.assertEqual(d["policies"]["parent_only"]["top_ties"], d["actions"])
            self.assertEqual(d["policies"]["parent_only"], d["policies"]["constant"])
        self.assertFalse(report["paid_enabled"])
        self.assertEqual(report["oracle_top1"], 12)
        self.assertFalse(report["margin_reachable"])
        self.assertLess(report["maximum_possible_gain"], self.protocol["minimum_gain"])
        self.assertLessEqual(report["combined_gain"], report["maximum_possible_gain"])

    def test_siblings_and_motifs_stay_together(self):
        for fold, train, test in split(self.rows, self.protocol):
            families = {r["family"] for _, _, r in test}
            self.assertEqual(families, set(self.protocol["groups"][fold]))
            self.assertTrue(families.isdisjoint(r["family"] for _, _, r in train))
        with self.assertRaisesRegex(ValueError, "resolution"):
            list(split(self.rows[:-1], self.protocol))
        wrong = deepcopy(self.protocol)
        wrong["groups"]["disc"].append("axle")
        with self.assertRaisesRegex(ValueError, "disjoint"):
            list(split(self.rows, wrong))

    def test_grade_never_treats_missing_mesh_as_zero_cost(self):
        ok = {
            "cad": "pass",
            "outcome": "measured",
            "elements": 100,
            "local": "no_witness",
            "global": "pass",
        }
        error = {
            **ok,
            "outcome": "generation_error",
            "global": None,
            "local": None,
            "elements": None,
        }
        labels = [error, {**ok, "cad": "fail"}, ok]
        result = grade([0, 1, 2], labels, legacy=True)
        self.assertEqual(result["first"], 3)
        self.assertFalse(result["success"])
        self.assertIsNone(result["excess_elements"])
        self.assertEqual(grade([0, 1], labels[:2], legacy=True)["attempts"], 2)
        with self.assertRaises(ValueError):
            grade([2], labels)
        with self.assertRaises(ValueError):
            target({**error, "outcome": "worker_error"})
        with self.assertRaises(ValueError):
            target({**error, "local": "no_witness"})
        for state in (None, "unverified"):
            with self.assertRaises(ValueError):
                target(
                    {
                        **ok,
                        "measurements": {},
                        "containment": state,
                        "eligibility": "screened",
                        "replication": "replicated_screen",
                    }
                )
        current = {
            **ok,
            "measurements": {
                "regions": [{"fixture_mm3": 1, "violation_mm3": 0}],
                "relative_volume_error": 0.001,
                "centroid_error_diagonals": 0.001,
            },
            "containment": "pass",
            "eligibility": "screened",
        }
        for replication in (
            None,
            "placement_or_seed_sensitive",
            "not_replicated",
            "review",
            "unverified",
        ):
            with self.assertRaisesRegex(ValueError, "replication"):
                target({**current, "replication": replication})
        self.assertTrue(target({**current, "replication": "replicated_screen"})[0])
        good = {**current, "replication": "replicated_screen"}
        for k, v in [
            ("violation_mm3", 0.01),
            ("fixture_mm3", False),
            ("sample_depth_mm", 0.5),
            ("radial_intrusion_mm", 0.01),
            ("boundary_triangle", 0),
        ]:
            corrupted = deepcopy(good)
            corrupted["measurements"]["regions"][0][k] = v
            with self.assertRaises(ValueError):
                target(corrupted)
        for drop in ("measurements", "replication", "containment", "eligibility"):
            with self.assertRaises(ValueError):
                target({k: v for k, v in good.items() if k != drop})
        for bad in (
            ok,
            {**good, "eligibility": "review", "replication": "review"},
            {**good, "local": "review"},
            {**good, "cad": "fail"},
        ):
            with self.assertRaises(ValueError):
                target(bad)
        with self.assertRaises(ValueError):
            target(good, legacy=True)
        with self.assertRaisesRegex(ValueError, "historical cohort"):
            evaluate(self.rows[:-1], self.protocol)

    def test_disallow_bad_cohort_or_invalid_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "manifest.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "cohort"):
                read_cohort(folder, self.protocol)
        x = self.rows[0][0]
        with self.assertRaises(ValueError):
            rank([x, x], [0, 1], 1)
        with self.assertRaises(ValueError):
            rank([x], [float("nan")], 1)

    def test_no_post_action_inputs(self):
        _, train, test = next(split(self.rows, self.protocol))
        public = [x for x, _, _ in test]
        poisoned = [
            {
                **x,
                "child": y,
                "family": r["family"],
                "label": not target(y, legacy=True)[0],
            }
            for x, y, r in test
        ]
        for name in self.protocol["features"]:
            self.assertEqual(
                predict(train, public, name, 10, legacy=True).tolist(),
                predict(train, poisoned, name, 10, legacy=True).tolist(),
            )
        x = public[0]
        self.assertEqual(
            vector(x, "parent_only"), vector({**x, "edits": []}, "parent_only")
        )
        self.assertEqual(vector(x, "dsl"), vector({**x, "graph": None}, "dsl"))
