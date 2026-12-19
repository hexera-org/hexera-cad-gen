import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forge.archive import archive, check_evidence
from forge.cases import variants
from forge.policy import selection
from forge.run import attempt, campaign
from forge.strict import loads
from test_forge import brief


class ResearchPolicy(unittest.TestCase):
    def test_gated_vs_research(self):
        doc = brief("clevis")
        doc["parameters"] = {k: v[:1] for k, v in doc["parameters"].items()}
        doc["edits"] = [
            e for e in doc["edits"] if e["id"] in ("shifted_pin", "detached")
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for mode in (False, True):
                folder = path / str(mode)
                summary = campaign(
                    [doc], folder, workers=2, mesh_size=3, research=mode
                )["families"]["clevis"]
                self.assertEqual(summary["target_detected"], 2)
                a, b, c = map(loads, (folder / "rows.jsonl").read_text().splitlines())
                self.assertEqual(a["status"], "pass")
                self.assertEqual(a["mesh"]["audit"]["status"], "pass")
                self.assertEqual(a["eligibility"], "review")
                self.assertGreater(
                    a["mesh"]["audit"]["local"]["regions"]["pin"]["depth_mm"], 0.2
                )
                for r in (b, c):
                    self.assertEqual(r["status"], "fail")
                    self.assertEqual(r["eligibility"], "cad_rejected")
                self.assertEqual(
                    b["mesh_outcome"], "measured" if mode else "policy_skip"
                )
                self.assertEqual(
                    c["mesh_outcome"], "audit_error" if mode else "policy_skip"
                )
                self.assertEqual(c["mesh"] is not None, mode)
                archive(folder, path / (str(mode) + ".zip"))
                b["eligibility"] = "screened"
                with self.assertRaises(ValueError):
                    check_evidence(list(variants(doc))[1], b, 3, 4, mode)

    def test_research_cannot_bypass_safety(self):
        row = {
            "status": "fail",
            "facts": {
                "bounds": [0, 0, 0, 100, 100, 100],
                "volume_mm3": 100,
                "area_mm2": 50,
                "solids": 2,
            },
            "checks": {
                "closed_incidence": {"status": "pass"},
                "roundtrip": {"status": "pass"},
            },
        }
        self.assertEqual(selection(row, 1, True), "budget_skip")
        row["checks"]["roundtrip"]["status"] = "fail"
        self.assertEqual(selection(row, 5, True), "structural_skip")
        with self.assertRaises(ValueError):
            campaign([], None, research=True)

    def test_interrupted_mesh_retains_cad(self):
        import subprocess

        real = subprocess.run

        def interrupt(*args, **kwargs):
            real(*args, **kwargs)
            raise subprocess.TimeoutExpired("simulated", 30)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("forge.run.subprocess.run", side_effect=interrupt),
        ):
            root = Path(tmp)
            c = next(variants(brief("manifold")))
            row = attempt(c, root, 30, 3)
            self.assertEqual(row["status"], "pass")
            self.assertEqual(row["mesh_outcome"], "interrupted")
            self.assertTrue(row["error"]["timeout"])
            self.assertEqual(row["eligibility"], "unverified")
            check_evidence(c, row, 3, 4)
