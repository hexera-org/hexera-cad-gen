import json
import tempfile
import unittest
from pathlib import Path

from forge.adversary import challenge
from test_studio import studio


class AdversaryTests(unittest.TestCase):
    def test_extra_cut_found_then_fixed(self):
        holdout = json.loads(
            (Path(__file__).parent / "examples" / "guide_holdout.json").read_text()
        )

        def propose(req):
            self.assertNotIn("back_land", json.dumps(req))
            if req["turn"] == 1:
                return [
                    *req["program"],
                    {
                        "op": "cut",
                        "id": "groove",
                        "shape": ["box", 26, 4, 5, 11, 1, 12],
                    },
                ]
            req["program"][-1]["shape"][-1] = 16
            return req["program"]

        with tempfile.TemporaryDirectory() as tmp:
            for revised in (False, True):
                doc = studio("guide")
                if not revised:
                    doc["spec"]["parameter_regions"] = [
                        r
                        for r in doc["spec"]["parameter_regions"]
                        if r["id"] != "step_surround"
                    ]
                report = challenge(
                    doc, holdout, Path(tmp) / str(revised), propose, budget=2
                )
                self.assertEqual(report["counterexamples"], int(not revised))
                self.assertEqual(
                    report["trials"][0]["result"],
                    "caught" if revised else "counterexample",
                )
                self.assertEqual(report["trials"][1]["result"], "no_conflict_observed")

    def test_bad_oracle_rejected(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            self.assertRaisesRegex(ValueError, "reference"),
        ):
            challenge(
                studio("guide"),
                [
                    {
                        "id": "incorrect",
                        "expect": "void",
                        "shape": ["box", 0, 0, 0, 1, 1, 1],
                    }
                ],
                Path(tmp) / "bad",
                lambda _: self.fail(),
            )
