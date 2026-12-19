import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import gmsh

from forge.cases import variants
from forge.inspect import inspect_step
from forge.worker import measure
from test_forge import brief


class ProbeDomain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gmsh.initialize([], readConfigFiles=False)
        gmsh.option.setNumber("General.Terminal", 0)

    @classmethod
    def tearDownClass(cls):
        gmsh.finalize()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = next(variants(brief("flange")))
        self.spec = self.case["spec"]

    def test_empty_domain_is_not_evidence(self):
        self.spec["regions"] = [
            {"id": "away", "expect": "void", "shape": ["box", 100, 100, 100, 1, 1, 1]},
            {"id": "tangent", "expect": "void", "shape": ["box", 24, 0, 0, 10, 2, 2]},
            {
                "id": "excluded",
                "expect": "void",
                "shape": ["box", 0, 0, 0, 50, 50, 50],
                "except": [["box", -25, -25, -25, 50, 50, 50]],
            },
        ]
        row = measure(self.case, self.root, 3.0)
        self.assertEqual(row["status"], "unverified")
        self.assertIsNone(row["mesh"])
        for r in self.spec["regions"]:
            self.assertEqual(row["checks"]["region:" + r["id"]]["status"], "unverified")

    def test_clearance_does_not_depend_on_tool_overrun(self):
        self.case["steps"][3]["shape"][1] = 18.021
        self.spec["regions"] = [
            {"id": name, "expect": "void", "shape": ["z", 18, 0, -n, 14 + 2 * n, 2.48]}
            for name, n in [("short", 1), ("long", 4900)]
        ]
        row = measure(self.case, self.root)
        a, b = [row["checks"]["region:" + name] for name in ("short", "long")]
        for check in (a, b):
            self.assertEqual(check["status"], "fail")
        self.assertAlmostEqual(a["occupied_fraction"], b["occupied_fraction"], places=9)
        self.assertAlmostEqual(a["fixture_mm3"], b["fixture_mm3"], places=7)

    def test_unclipped_material_and_inertia_roundtrip(self):
        self.spec["regions"] = [
            {
                "id": "too_long",
                "expect": "material",
                "shape": ["box", 10, 1, -1, 1, 1, 4],
            }
        ]
        row = measure(self.case, self.root)
        self.assertAlmostEqual(
            row["checks"]["region:too_long"]["occupied_fraction"], 0.75
        )
        before = deepcopy(row["before"])
        before["inertia_mm5"][0] *= 1.01
        changed = inspect_step(
            self.root / "part.step", self.spec, self.case["values"], before
        )
        self.assertEqual(changed["checks"]["roundtrip"]["status"], "fail")
