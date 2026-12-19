import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import gmsh
import numpy as np

from forge import datum
from forge.archive import check_evidence
from forge.cases import variants
from forge.invariants import qualify
from forge.policy import experiment
from forge.replication import placed
from forge.run import attempt, campaign
from forge.strict import loads
from forge.transitions import labels, pre_edit
from test_studio import studio


class DatumTests(unittest.TestCase):
    def test_mesh_rejects_missing_or_reversed_pocket_surface(self):
        case = next(variants(studio("shoe")))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            row = attempt(case, root, 30, 3.0)
            self.assertEqual(row["eligibility"], "screened")
            check_evidence(case, row, 3.0, 6)
            coverage = row["mesh"]["audit"]["containment"]["rectangular_pocket"]
            self.assertEqual(coverage["status"], "pass")
            coverage["patches"][0]["covered_mm2"] = 0.0
            with self.assertRaisesRegex(ValueError, "pocket"):
                check_evidence(case, row, 3.0, 6)
            gmsh.initialize([], readConfigFiles=False)
            try:
                gmsh.option.setNumber("General.Terminal", 0)
                gmsh.open(str(root / case["id"] / "part.msh"))
                tags, xyz, _ = gmsh.model.mesh.getNodes()
                _, triangles = gmsh.model.mesh.getElementsByType(2)
                order = tags.argsort()
                points = xyz.reshape(-1, 3)[order]
                surface = np.searchsorted(tags[order], triangles).reshape(-1, 3)
                floor = np.all(np.isclose(points[surface, 2], 3), axis=1)
                actual = row["checks"]["rectangular_pocket"]["actual"]
                self.assertEqual(
                    datum.mesh_coverage(points, surface, actual, 8)["status"], "pass"
                )
                for bad in (surface[~floor], surface[:, ::-1]):
                    self.assertEqual(
                        datum.mesh_coverage(points, bad, actual, 8)["status"], "review"
                    )
            finally:
                gmsh.finalize()

    def test_oversized_wrong_angle_control_cannot_qualify(self):
        doc = studio("shoe")
        doc["edits"][0]["replace"] = ["rotbox", 22, 14, 3, 15, 6.4, 7, 30]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            report = campaign([doc], root, workers=4, mesh_size=3.0)["families"]["shoe"]
            self.assertFalse(report["qualified"])
            self.assertEqual(report["rejected_positives"], ["shoe-spare"])
            row = loads((root / "shoe-spare/result.json").read_bytes())
            self.assertTrue(
                all(
                    c["status"] == "pass"
                    for k, c in row["checks"].items()
                    if k != "rectangular_pocket"
                )
            )
            self.assertAlmostEqual(
                row["checks"]["rectangular_pocket"]["angle_error_deg"], 5.0
            )
            self.assertEqual(row["mesh_outcome"], "policy_skip")

    def test_translation_rotation_shift_and_equivalent_axis(self):
        doc = studio("shoe")
        case = next(c for c in variants(doc) if c["kind"] == "control")
        for i, (arm, angle, offset, status) in enumerate(
            [
                ("baseline", -155, 0, "pass"),
                ("rotate_z90", 25, 0, "pass"),
                ("translate_x100", 25, 0, "pass"),
                ("baseline", 25, 0.05, "fail"),
            ]
        ):
            modified = deepcopy(case)
            modified["steps"][1]["shape"][-1] = angle
            modified["steps"][1]["shape"][1] += offset
            moved = placed(modified, arm)
            with self.subTest(i=i), tempfile.TemporaryDirectory() as tmp:
                row = attempt(moved, Path(tmp), 30)
                self.assertEqual(row["status"], status)
                check_evidence(moved, row, None, 6)
                row["checks"]["rectangular_pocket"]["actual"]["angle_deg"] += 2
                with self.assertRaisesRegex(ValueError, "pocket"):
                    check_evidence(moved, row, None, 6)

    def test_contract_and_measurement_separate(self):
        doc = studio("shoe")
        case = next(variants(doc))
        x = pre_edit(case, case, None, experiment(3.0, True), doc["spec"])
        self.assertEqual(x["constraints"]["rectangular_pocket"]["angle_deg"], 25)
        self.assertNotIn("long_mm", x["constraints"]["rectangular_pocket"])
        with tempfile.TemporaryDirectory() as tmp:
            row = attempt(case, Path(tmp), 30)
            observed = labels(row, None, case=case)["measurements"][
                "rectangular_pocket"
            ]
            self.assertAlmostEqual(observed["long_mm"], 12.0)
            self.assertAlmostEqual(observed["short_mm"], 5.0)
        doc["spec"].pop("rectangular_pocket")
        with self.assertRaisesRegex(ValueError, "mandatory"):
            qualify(doc)

    def test_ambiguous_floor_and_angle_are_not_accepted(self):
        doc = studio("shoe")
        control = next(c for c in variants(doc) if c["kind"] == "control")
        control["steps"].append(
            {
                "id": "shallow",
                "op": "cut",
                "shape": ["rotbox", 22, 14, 3.5, 16.5, 7.5, 5, 25],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            row = attempt(control, Path(tmp), 30, 3.0)
            self.assertEqual(
                row["checks"]["rectangular_pocket"]["status"], "unverified"
            )
            self.assertEqual(row["status"], "unverified")
            self.assertIsNone(row["mesh"])
        doc["spec"]["rectangular_pocket"]["angle_deg"] = 30
        with self.assertRaisesRegex(ValueError, "mandatory"):
            qualify(doc)
