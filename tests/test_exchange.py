import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import exchange, package
from data_gen.isolation import ROOT
from data_gen.strict import loads
from ops import cli


class CADExchange(unittest.TestCase):
    def test_adapter_corrects_then_exports(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            result = cli.main(
                [
                    "cad-author",
                    "manifold",
                    str(root),
                    "--author",
                    "scripted",
                    "--command",
                    sys.executable,
                    str(ROOT / "examples/manifold_replay.py"),
                ]
            )
            self.assertEqual(result, 0)
            history = loads((root / "attempts/history.json").read_bytes())
            self.assertEqual([t["passed_probes"] for t in history], [False, True])
            self.assertIn("region:branch", history[0]["feedback"]["violations"])
            self.assertTrue((root / "accepted/model.step").is_file())
            self.assertTrue(package.verify(root / "accepted")["verified"])
            self.assertFalse((root / "collection.json").exists())
            self.assertFalse((root / "accepted/history.json").exists())

    def test_reference_population(self):
        from data_gen.cases import variants

        self.assertEqual(len(exchange.BRIEFS), 31)
        total = sum(
            len(list(variants({**exchange.document(k), "edits": []})))
            for k in exchange.BRIEFS
        )
        self.assertEqual(total, 207)
        inventory = exchange.inventory()
        self.assertEqual(inventory["fixed"], 117)
        self.assertEqual(inventory["recipes"], 148)
        self.assertEqual(sum(inventory["operation_counts"].values()), 148)

    def test_thin_floor_rejected_with_feedback(self):
        steps = exchange.document("guide")["program"]
        fault = {"id": "extra", "op": "cut", "shape": ["box", 6, 1, 0.1, 4, 3, 17]}
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            with self.assertRaisesRegex(ValueError, "no accepted candidate"):
                exchange.author_package(
                    "guide", root, lambda _: {"program": steps + [fault]}, "fault-test"
                )
            history = loads((root / "attempts/history.json").read_bytes())
            self.assertEqual(len(history), 3)
            self.assertFalse((root / "accepted").exists())
            check = history[0]["feedback"]["violations"]["thin_planar_web"]
            self.assertAlmostEqual(check["measured_mm"], 0.1)
            self.assertEqual(check["minimum_mm"], 0.5)

    def test_small_pocket_is_not_novelty_evidence(self):
        steps = exchange.document("guide")["program"]
        steps.append({"id": "extra", "op": "cut", "shape": ["box", 6, 1, 15, 4, 3, 2]})
        files = exchange.program_files("guide", steps)
        summary = exchange.quality_summary(files)
        self.assertEqual(summary["reference_relation"], "near_reference_review")
        self.assertFalse(summary["novelty_established"])
        for row in loads(files["verification.json"])["grid"]:
            self.assertAlmostEqual(
                row["reference_overlap"]["removed_mm3"], 12, places=5
            )
            self.assertAlmostEqual(row["reference_overlap"]["added_mm3"], 0, places=5)

    def test_dependency_chain(self):
        for stage, failed in enumerate(("seat_fit", "pilot_web", "cover_alignment")):
            report, _ = exchange.check_carrier(34, stage)
            self.assertFalse(report["interfaces"]["accepted"])
            self.assertFalse(report["interfaces"]["checks"][failed])
            if stage == 1:
                self.assertFalse(report["interfaces"]["checks"]["components"])
                thin = report["components"]["housing"]["checks"]["wall_screen"]
                self.assertAlmostEqual(thin["measured_mm"], 0.35)
        for od in range(28, 35):
            files = exchange.assembly(od)
            fit = loads(files["metadata.json"])["measured_fit"]
            self.assertTrue(all(fit["checks"].values()))
            self.assertEqual(len(fit["overlap_mm3"]), 6)
            self.assertAlmostEqual(fit["seat_gap_mm"], 0.05)
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "assembly"
            package.publish(root, files)
            self.assertTrue(package.verify(root)["verified"])
            (root / "cover.step").write_bytes(files["shaft.step"])
            with self.assertRaisesRegex(ValueError, "replay mismatch"):
                package.verify(root)

    def test_alternate_feature_plan(self):
        steps = exchange.document("guide")["program"]
        steps[1], steps[2] = steps[2], steps[1]
        files = exchange.program_files("guide", steps)
        self.assertEqual(
            exchange.quality_summary(files)["reference_relation"],
            "same_solid_within_tolerance",
        )
        self.assertEqual(len(loads(files["verification.json"])["grid"]), 6)
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "design"
            package.publish(root, files)
            self.assertTrue(package.verify(root)["verified"])
        steps[2]["shape"] = ["z", 10, 12, -1, 18, 3]
        with self.assertRaisesRegex(ValueError, "CAD probe failed"):
            exchange.program_files("guide", steps)

    def test_untrusted_input(self):
        for steps in (
            None,
            [],
            [{"id": "body", "op": "exec", "shape": ["box", 0, 0, 0, 1, 2, 3]}],
        ):
            with self.assertRaises(ValueError):
                exchange.program_files("guide", steps)
        with self.assertRaises(ValueError):
            exchange.document("../guide")
        with self.assertRaises(ValueError):
            exchange.check_carrier(True, 3)
