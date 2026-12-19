import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gmsh

from forge.cases import variants
from forge.run import attempt, campaign
from forge.strict import loads
from forge.worker import measure
from test_studio import studio


class EngineeringTruth(unittest.TestCase):
    def test_tapered_control_must_not_exceed_maximum_at_web_mouth(self):
        for r0, r1 in [(4.012, 2.1), (2.1, 4.012)]:
            doc = studio("carrier")
            doc["edits"][0]["replace"] = ["frustum", 18, 14, 0, 0, 0, 14, r0, r1]
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                if r0 > 4:
                    result = campaign([doc], root / "campaign", workers=4)["families"][
                        "carrier"
                    ]
                    self.assertFalse(result["qualified"])
                    self.assertEqual(result["rejected_positives"], ["carrier-clear"])
                case = next(c for c in variants(doc) if c["kind"] == "control")
                row = attempt(case, root, 30, 3.0)
                self.assertEqual(row["checks"]["region:sleeve"]["status"], "fail")
                self.assertEqual(row["mesh_outcome"], "policy_skip")

    def test_sub_kernel_floor_and_bore_disagreement_is_quarantined(self):
        for family, label, dim in [("shoe", "floor", 3), ("guide", "channel", -1)]:
            for deficit in (5e-7, 2e-7, 1e-8, 1e-10):
                if family == "guide" and deficit == 5e-7:
                    continue  # OCC detects this deficit without disagreement.
                case = next(variants(studio(family)))
                case["steps"][1]["shape"][dim] = 3 - deficit
                with (
                    self.subTest(family=family, deficit=deficit),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    row = attempt(case, Path(tmp), 30, 3.0, True)
                    self.assertEqual(row["status"], "unverified")
                    self.assertEqual(row["mesh_outcome"], "unverified_cad")
                    check = row["checks"]["region:" + label]
                    self.assertEqual(check["status"], "unverified")
                    if family == "shoe" and deficit >= 2e-7:
                        self.assertEqual(
                            row["checks"]["rectangular_pocket"]["status"], "fail"
                        )
                    self.assertEqual(
                        check["boolean"]["status"],
                        "fail" if deficit == 5e-7 else "pass",
                    )
                    self.assertGreater(check["margin_mm"], 0.0)

    def test_full_bore_sliver_disqualifies_entire_campaign(self):
        doc = studio("guide")
        doc["program"].append(
            {
                "id": "sliver",
                "op": "add",
                "shape": ["box", 13.995, 8, 7.995, 0.01, 4.1, 0.01],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "run"
            result = campaign([doc], folder, workers=4)["families"]["guide"]
            row = loads((folder / "guide-nominal/result.json").read_bytes())
            self.assertEqual(row["crosscheck"]["status"], "consistent")
            channel = row["checks"]["region:channel"]
            self.assertLess(channel["occupied_fraction"], 1e-6)
            self.assertGreater(channel["violation_mm3"], 0)
            self.assertEqual(channel["status"], "fail")
            self.assertFalse(result["qualified"])
            self.assertEqual(result["positive_pass"], 0)

    def test_shallow_and_localized_floor_violations(self):
        for localized in (False, True):
            doc = studio("shoe")
            if localized:
                doc["program"].append(
                    {
                        "id": "nick",
                        "op": "cut",
                        "shape": ["box", 20, 13, 2.991, 0.01, 0.01, 1],
                    }
                )
            else:
                doc["program"][1]["shape"][3] = 2.991
            with tempfile.TemporaryDirectory() as tmp:
                row = attempt(next(variants(doc)), Path(tmp), 30, 3)
                self.assertEqual(row["checks"]["region:floor"]["status"], "fail")
                self.assertEqual(row["mesh_outcome"], "policy_skip")

    def test_disagreement_cannot_count_as_detected_fault(self):
        case = next(c for c in variants(studio("shoe")) if c["kind"] == "mutant")
        gmsh.initialize([], readConfigFiles=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            with (
                tempfile.TemporaryDirectory() as tmp,
                patch("forge.worker.compare", return_value={"status": "disagreement"}),
            ):
                row = measure(case, Path(tmp), 3, True)
                self.assertEqual(row["status"], "unverified")
                self.assertEqual(row["mesh_outcome"], "unverified_cad")
        finally:
            gmsh.finalize()
