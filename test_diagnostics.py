import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from forge.diagnostics import analyze, read_run, shortcuts
from forge.refinement import assess, classify
from forge.run import campaign
from test_forge import brief


class DiagnosticTests(unittest.TestCase):
    def test_extended_mechanical_screen_requires_moment_and_complete_pairs(self):
        data = Path(__file__).parent / "data"
        rows = [
            json.loads(line)
            for line in (data / "physics-v7.jsonl").read_text().splitlines()
        ]
        self.assertEqual(len(rows), 108)
        report = assess(rows, extended=True)
        self.assertEqual(report, json.loads((data / "refinement-v7.json").read_text()))
        coarse = json.loads((data / "refinement-v4.json").read_text())
        for item, old in zip(report["comparisons"], coarse["comparisons"], strict=True):
            self.assertEqual(
                {**item["coarse"], "family": item["family"], "edit": item["edit"]}, old
            )
            self.assertEqual(item["delta"][:3], item["coarse"]["delta"])
            self.assertEqual(item["delta"][3:], item["fine"]["delta"])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            assess(rows[:-1], extended=True)
        rows[0]["physics"].pop("relative_moment_imbalance")
        with self.assertRaisesRegex(ValueError, "physics evidence"):
            assess(rows, extended=True)

    def test_reproduce_published_evidence(self):
        data = Path(__file__).parent / "data"
        runs = [
            read_run(data / f"forge-v4-{n}.zip") for n in ("coarse", "medium", "fine")
        ]
        self.assertEqual(
            analyze(runs), json.loads((data / "diagnostics-v4.json").read_text())
        )
        physics = [
            json.loads(line)
            for line in (data / "physics-v4.jsonl").read_text().splitlines()
        ]
        self.assertEqual(
            assess(physics), json.loads((data / "refinement-v4.json").read_text())
        )

    def test_shortcut_not_validation_accuracy(self):
        data = [
            {"size": 3, "family": f, "kind": "control", "has_target": False, "label": f}
            for f in ("a", "b")
            for _ in range(3)
        ]
        result = shortcuts(data)
        self.assertEqual(result["family_only"]["correct_in_sample"], 6)
        self.assertEqual(result["majority"]["correct_in_sample"], 3)
        self.assertEqual(
            sum(x["correct"] for x in result["size_leave_family_out"].values()), 0
        )
        self.assertTrue(shortcuts([])["constant_or_empty"])

    def test_matched_campaigns(self):
        doc = brief("manifold")
        doc["parameters"] = {k: v[:1] for k, v in doc["parameters"].items()}
        doc["edits"] = [doc["edits"][2]]
        with tempfile.TemporaryDirectory() as tmp:
            runs = []
            for h in (3, 6):
                root = Path(tmp) / str(h)
                campaign([doc], root, workers=2, mesh_size=h, research=True)
                runs.append(read_run(root))
            report = analyze(runs)
            self.assertEqual(report["attempts"], 4)
            self.assertIn(
                "cad: perfect in-sample shortcut via target_present",
                report["trainability_warnings"],
            )
            self.assertEqual(report["sizes_coarse_to_fine_mm"], [6, 3])
            self.assertEqual(report["coverage"][0]["rejected_but_meshed"], 1)
            self.assertEqual(
                report["shortcuts"]["cad"]["target_present"]["correct_in_sample"], 4
            )
            with self.assertRaises(ValueError):
                analyze(runs[:1] * 2)
            wrong = deepcopy(runs)
            wrong[0][0]["experiment"]["selection"] = "gated"
            with self.assertRaises(ValueError):
                analyze(wrong)
            wrong = deepcopy(runs)
            wrong[0].pop()
            with self.assertRaises(ValueError):
                analyze(wrong)

    def test_uncertainty(self):
        self.assertTrue(classify([1, 1, 1], [0.95, 1.02, 0.99])["sign_reversal"])
        self.assertEqual(
            classify([1, 1, 1], [1.2, 1.2, 1.2])["status"], "stable_screen"
        )
        self.assertEqual(classify([1, 2, 3], [1.1, 2.2, 3.3])["status"], "ambiguous")
        self.assertEqual(classify([1, None, 1], [1, 1, 1])["status"], "not_measured")
        with self.assertRaises(ValueError):
            classify([1, 2], [1, 2])
        with self.assertRaises(ValueError):
            classify([1, 1, 1], [1, 1, float("nan")])

    def test_reject_partial_pilot_or_changed_load(self):
        original = json.loads(
            (Path(__file__).parent / "data" / "batch1.jsonl")
            .read_text()
            .splitlines()[0]
        )
        with self.assertRaisesRegex(ValueError, "incomplete"):
            assess([original])
        original["setup"]["force"][0] += 1
        with self.assertRaisesRegex(ValueError, "changed setup"):
            assess([original])
