import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import gmsh
import numpy as np

import test_generate
from designs import DESIGNS
from elasticity import solve
from forge import reference, verification
from forge.strict import key, loads


class Verification(unittest.TestCase):
    def test_reference_frame_and_nonconvergence(self):
        xyz, cells, ends = test_generate.Mechanics().cube()
        design = replace(DESIGNS[0], length=1, width=1, depth=1, force=(1.0, 2.0, -5.0))
        transform = {
            "rotation": verification.ROTATION,
            "translation": verification.TRANSLATION,
        }
        gmsh.initialize([], readConfigFiles=False)
        try:
            for degree in (1, 2):
                actual = reference.solve(xyz, cells, design, degree, **transform)
                expected = solve(
                    xyz,
                    cells,
                    ends,
                    1,
                    1,
                    {
                        "force": design.force,
                        "displacement_degree": degree,
                        "young": 70000.0,
                        "poisson": 0.33,
                    },
                )
                for field in verification.FIELDS:
                    self.assertAlmostEqual(
                        expected[field] / actual[field], 1.0, places=8
                    )
                with self.assertRaisesRegex(ValueError, "converge"):
                    reference.solve(xyz, cells, design, degree, **transform, maxiter=1)
                with self.assertRaisesRegex(ValueError, "setup"):
                    reference.solve(
                        xyz,
                        cells,
                        design,
                        degree,
                        rotation=-np.eye(3),
                        translation=[0, 0, 0],
                    )
        finally:
            gmsh.finalize()

    def test_frozen_comparisons_and_joint_scaling(self):
        folder = Path(__file__).parent / "data/v11/verification"
        plan = loads((folder / "plan.json").read_bytes())
        self.assertEqual(plan["rotation"], verification.ROTATION.tolist())
        self.assertEqual(plan["translation_mm"], verification.TRANSLATION)
        self.assertEqual(plan["relative_threshold"], verification.TOLERANCE)
        self.assertEqual(key(plan["frozen"]), key(verification.FROZEN))
        rows = loads((folder / "measurements.json").read_bytes())
        self.assertEqual(
            plan["jobs"],
            [{k: r[k] for k in ("family", "size_mm", "focused")} for r in rows],
        )
        report = verification.assess(rows)
        self.assertEqual(report, loads((folder / "report.json").read_bytes()))
        self.assertEqual(report["compared_solves"], 144)
        self.assertEqual(report["failures"], [])
        self.assertFalse(report["physical_validation"])
        with self.assertRaises(ValueError):
            verification.assess(rows[:-1])
        lost = [{**rows[0], "error": "TimeoutExpired"}, *rows[1:]]
        incomplete = verification.assess(lost)
        self.assertEqual(incomplete["status"], "unverified")
        self.assertEqual(incomplete["compared_solves"], 140)
        altered = deepcopy(rows)
        altered[0]["ends_sha256"] = "wrong"
        with self.assertRaisesRegex(ValueError, "interface"):
            verification.assess(altered)
        for pair in rows:
            for entry in pair["actions"].values():
                for degree in ("p1", "p2"):
                    for field in (
                        "energy_nmm",
                        "compliance_nmm",
                        "max_displacement_mm",
                    ):
                        entry[degree][field] *= 10
        disagreement = verification.assess(rows)
        self.assertEqual(disagreement["status"], "unverified")
        self.assertEqual(len(disagreement["failures"]), 36)
