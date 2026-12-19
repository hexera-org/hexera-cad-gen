import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forge.cases import variants
from forge.explore import explore
from forge.run import attempt
from test_studio import studio


class Exploration(unittest.TestCase):
    def test_reproducible_history_and_failed_attempts(self):
        doc = studio("carrier")

        def fake(case, root, timeout, size, research):
            self.assertTrue(research)
            if size == 6:
                return {
                    "error": {"stage": "worker"},
                    "status": "unverified",
                    "mesh_outcome": "worker_error",
                }
            return {
                "status": "pass",
                "mesh_outcome": "measured",
                "mesh": {
                    "elements": 10,
                    "audit": {"status": "pass", "local": {"status": "review"}},
                },
            }

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("forge.explore.attempt", side_effect=fake),
        ):
            first, second = [
                explore(doc, Path(tmp) / name, budget=8, seed=45)
                for name in ("first", "second")
            ]
            self.assertEqual(first, second)
            self.assertEqual(first["attempts"], 27)
            self.assertFalse(first["bins"])
            seen = set()
            for i, item in enumerate(first["ledger"]):
                if i:
                    self.assertIn(item["parent"], seen)
                self.assertNotIn(item["child"], seen)
                seen.add(item["child"])

    def test_dimension_is_not_a_mesh_tolerance(self):
        cases = list(variants(studio("carrier")))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            row = attempt(cases[2], root, 30, 3.0)
            self.assertEqual(row["checks"]["region:drill"]["status"], "pass")
            self.assertNotIn("drill", row["mesh"]["audit"]["local"]["regions"])
            self.assertIn("cable", row["mesh"]["audit"]["local"]["regions"])
            altered = cases[0]
            altered["steps"][-1]["shape"][-1] = 2.8
            rejected = attempt(altered, root, 30, 3.0)
            self.assertEqual(rejected["checks"]["region:drill_wall"]["status"], "fail")
            self.assertEqual(rejected["status"], "fail")
