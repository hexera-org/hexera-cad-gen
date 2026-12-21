import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import gmsh

from data_gen.inspect import inspect_step
from data_gen.program import compile_steps
from data_gen.worker import measure

from .test_session import HOLE, STOCK, TASK


class Contracts(unittest.TestCase):
    def test_refuse_code_and_bad_dimensions(self):
        for value in (
            True,
            -2,
            0,
            float("nan"),
            float("inf"),
            "$none",
            "1+1",
            {"eval": "1"},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                compile_steps(
                    [{"id": "x", "op": "add", "shape": ["box", 0, 0, 0, 1, 1, value]}],
                    {},
                )


class RealGeometry(unittest.TestCase):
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

    def case(self):
        return {
            "steps": compile_steps([STOCK, HOLE], {"radius": 2}),
            "values": {"radius": 2},
            "spec": {
                "bounds": TASK["public"]["bounds"],
                **TASK["private"],
                "topology": {"handles": 1, "cavities": 0},
                "openings": {"zmin": 1},
            },
        }

    def test_missing_and_oversize_and_blind_faults(self):
        for tool in (None, ["z", 15, 10, -1, 8, 3], ["z", 15, 10, -1, 5, 2]):
            c = self.case()
            if tool is None:
                c["steps"].pop()
            else:
                c["steps"][1]["shape"] = tool
            self.assertEqual(measure(c, self.root)["status"], "fail")

    def test_identical_global_properties_not_enough(self):
        c = self.case()
        control = measure(c, self.root)
        c["steps"][1]["shape"][1] += 1
        shifted = measure(c, self.root)
        for k in ("volume_mm3", "area_mm2", "faces"):
            self.assertAlmostEqual(control["facts"][k], shifted["facts"][k])
        self.assertEqual(shifted["structure"], "pass")
        self.assertEqual(shifted["status"], "fail")

    def test_extra_hole_outside_fixtures(self):
        c = self.case()
        c["steps"].append({"id": "extra", "shape": ["z", 4, 4, -1, 8, 1], "op": "cut"})
        row = measure(c, self.root)
        self.assertEqual(
            row["checks"]["openings:zmin"],
            {"expected": 1, "actual": 2, "status": "fail"},
        )
        self.assertTrue(
            all(
                v["status"] == "pass"
                for k, v in row["checks"].items()
                if k.startswith("region:")
            )
        )
        self.assertEqual(row["status"], "fail")

    def test_off_fixture_tunnels_and_sealed_cavities(self):
        for shape in (["x", -1, 2, 3, 32, 0.8], ["z", 5, 5, 1, 2, 1]):
            c = self.case()
            c["steps"].append({"id": "leak", "shape": shape, "op": "cut"})
            row = measure(c, self.root)
            self.assertEqual(row["structure"], "pass")
            self.assertEqual(row["checks"]["topology"]["status"], "fail")
            self.assertEqual(row["status"], "fail")

    def test_failed_probe_never_approves_and_tampering_fails(self):
        c = self.case()
        result = measure(c, self.root)
        path = self.root / "part.step"
        with patch("data_gen.inspect.occupancy", side_effect=RuntimeError("failed")):
            self.assertEqual(
                inspect_step(path, c["spec"], c["values"])["status"], "unverified"
            )
        before = deepcopy(result["before"])
        before["volume_mm3"] *= 2
        self.assertEqual(
            inspect_step(path, c["spec"], c["values"], before)["structure"], "fail"
        )

    def test_silent_operation_rejected(self):
        c = self.case()
        c["steps"].append(
            {"id": "miss", "shape": ["box", 100, 100, 100, 1, 1, 1], "op": "cut"}
        )
        result = measure(c, self.root)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["checks"]["effective_steps"]["ineffective"], ["miss"])
