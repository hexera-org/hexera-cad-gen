import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gmsh
import numpy as np

from forge.cases import variants
from forge.crosscheck import compare, validate_comparison
from forge.inspect import import_step
from forge.local import margin
from forge.program import resolve
from forge.strict import loads
from forge.worker import measure


def studio(family):
    return loads((Path(__file__).parent / "studio" / (family + ".json")).read_text())


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gmsh.initialize([], readConfigFiles=False)
        gmsh.option.setNumber("General.Terminal", 0)

    @classmethod
    def tearDownClass(cls):
        gmsh.finalize()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_dimensions_and_orientation(self):
        for shape in [
            ["rotbox", 0, 0, 0, 1, 1, 1, 181],
            ["cylinder", 0, 0, 0, 0, 0, 0, 1],
            ["frustum", 0, 0, 0, 2, 0, 0, 1, 1],
        ]:
            with self.assertRaises(ValueError):
                resolve(shape, {})
        self.assertGreater(
            margin(np.array([1.0, 0, 0]), ["cylinder", 2, 0, 0, -2, 0, 0, 1]), 0
        )
        self.assertGreater(
            margin(np.array([0.0, 2.0, 1.0]), ["rotbox", 0, 0, 0, 6, 1, 2, 90]), 0
        )
        self.assertLess(
            margin(np.array([2.0, 0, 1.0]), ["frustum", 0, 0, 0, 0, 0, 4, 1, 3]), 0
        )

    def test_independent_mismatch_not_approved(self):
        case = next(variants(studio("guide")))
        with patch("forge.worker.compare", return_value={"status": "disagreement"}):
            r = measure(case, self.root, 3.0)
        self.assertEqual(r["status"], "unverified")
        self.assertIsNone(r["mesh"])

    def test_detect_changed_artifact(self):
        guide = list(variants(studio("guide")))
        measure(next(c for c in guide if c["id"] == "guide-parallel"), self.root)
        facts = import_step(self.root / "part.step")
        report = compare(facts["bounds"], guide[0]["steps"])
        self.assertEqual(report["status"], "disagreement")
        self.assertTrue(report["examples"])
        validate_comparison(report, guide[0], facts)
        report["status"] = "consistent"
        with self.assertRaises(ValueError):
            validate_comparison(report, guide[0], facts)

    def test_design_and_hidden_edits(self):
        for family in ("guide", "shoe", "nozzle"):
            for case in variants(studio(family)):
                if case["kind"] == "probe":
                    continue
                with self.subTest(case=case["id"]):
                    r = measure(case, self.root)
                    self.assertNotIn("error", r)
                    self.assertEqual(r["crosscheck"]["status"], "consistent")
                    if case["target"]:
                        self.assertEqual(r["checks"][case["target"]]["status"], "fail")
                    else:
                        self.assertEqual(r["status"], "pass")
                        np.testing.assert_allclose(
                            r["facts"]["bounds"], case["spec"]["bounds"], atol=1e-6
                        )
