import tempfile
import unittest
from pathlib import Path

from forge import responses, taper
from forge.archive import check_evidence
from forge.cases import variants
from forge.invariants import qualify
from forge.policy import experiment
from forge.replication import placed
from forge.run import attempt, campaign
from forge.transitions import labels, pre_edit
from test_studio import studio


class TaperTests(unittest.TestCase):
    def test_schema_valid_eccentric_control_does_not_qualify(self):
        doc = studio("nozzle")
        doc["edits"][0]["replace"][1] = 0.4
        self.assertTrue(
            responses.conforms({"edits": doc["edits"]}, responses.schema("challenger"))
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = campaign([doc], Path(tmp) / "run", workers=4)["families"]["nozzle"]
            self.assertFalse(result["qualified"])
            self.assertEqual(result["rejected_positives"], ["nozzle-relaxed"])
        doc["spec"].pop("coaxial_taper")
        with self.assertRaisesRegex(ValueError, "mandatory"):
            qualify(doc)

    def test_taper_datum_measured_not_inferred(self):
        doc = studio("nozzle")
        for offset, status in [(0, "pass"), (0.4, "fail")]:
            doc["edits"][0]["replace"][2] = offset
            cases = list(variants(doc))
            control = next(c for c in cases if c["kind"] == "control")
            x = pre_edit(cases[0], control, None, experiment(3, True), doc["spec"])
            self.assertNotIn("actual", x["constraints"]["coaxial_taper"])
            for arm in ("baseline", "translate_x100", "rotate_z90"):
                with (
                    self.subTest(arm=arm, offset=offset),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    case = placed(control, arm)
                    row = attempt(case, Path(tmp), 30)
                    self.assertEqual(row["status"], status)
                    self.assertTrue(
                        all(
                            c["status"] == "pass"
                            for k, c in row["checks"].items()
                            if k != "coaxial_taper"
                        )
                    )
                    observed = labels(row, None, case=case)["measurements"][
                        "coaxial_taper"
                    ]
                    self.assertAlmostEqual(observed["max_offset_mm"], offset)
                    self.assertAlmostEqual(observed["expansion_mm"], 4.5)
                    check_evidence(case, row, None, 6)
                    row["checks"]["coaxial_taper"]["actual"]["outlet"]["center_mm"][
                        1
                    ] += 2
                    with self.assertRaisesRegex(ValueError, "taper"):
                        check_evidence(case, row, None, 6)

    def test_unsupported_and_inverted_bores(self):
        doc = studio("nozzle")
        with self.assertRaises(ValueError):
            taper.validate({"center_mm": [0, 1]}, doc["spec"]["bounds"])
        doc["edits"][0]["replace"] = ["z", 0, 0, -1, 26, 8]
        cases = {c["id"]: c for c in variants(doc)}
        with tempfile.TemporaryDirectory() as tmp:
            for name, expected in [
                ("relaxed", "unverified"),
                ("inverted", "fail"),
                ("blind", "unverified"),
            ]:
                case = cases["nozzle-" + name]
                row = attempt(case, Path(tmp), 30)
                self.assertEqual(row["checks"]["coaxial_taper"]["status"], expected)
                self.assertNotEqual(row["status"], "pass")
                check_evidence(case, row, None, 6)
