import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import gmsh

from forge.cases import variants
from forge.inspect import inspect_step
from forge.program import compile_steps
from forge.run import attempt, campaign, summarize
from forge.worker import measure

BRIEFS = Path(__file__).parent / "briefs"


def brief(name):
    return json.loads((BRIEFS / (name + ".json")).read_text())


class Contracts(unittest.TestCase):
    def test_lineage(self):
        for path in BRIEFS.glob("*.json"):
            cases = list(variants(brief(path.stem)))
            self.assertEqual(len(cases), 16 + len(brief(path.stem)["edits"]))
            self.assertEqual(len({c["parent"] for c in cases}), 1)
            self.assertEqual(len({c["contract"] for c in cases}), 1)
            self.assertEqual(len({c["child"] for c in cases}), len(cases))
            self.assertEqual(cases[0]["parent"], cases[0]["child"])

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
        d = brief("flange")
        d["edits"][0]["spec"] = {}
        with self.assertRaises(ValueError):
            list(variants(d))

    def test_reject_overbudget_before_writing(self):
        d = brief("manifold")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "new"
            with self.assertRaises(ValueError):
                campaign([d], root, mesh_size=0.1)
            self.assertFalse(root.exists())

    def test_worker_timeout_not_a_mutation_kill(self):
        c = list(variants(brief("clevis")))[-1]
        with tempfile.TemporaryDirectory() as tmp:
            row = attempt(c, Path(tmp), timeout=0.00001)
            payload = json.loads((Path(tmp) / c["id"] / "input.json").read_text())
            self.assertEqual(set(payload["case"]), {"values", "steps", "spec"})
            self.assertEqual(row["status"], "unverified")
            self.assertEqual(
                summarize([row])["families"]["clevis"]["target_detected"], 0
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

    def test_missing_and_oversize_and_blind_faults(self):
        for name in ("flange", "clevis", "manifold"):
            for c in variants(brief(name)):
                if c["kind"] == "probe":
                    continue
                with self.subTest(case=c["id"]):
                    result = measure(c, self.root)
                    self.assertNotIn("error", result)
                    if c["target"]:
                        self.assertEqual(
                            result["checks"][c["target"]]["status"], "fail"
                        )
                    else:
                        self.assertEqual(result["status"], "pass")

    def test_identical_global_properties_not_enough(self):
        cases = list(variants(brief("flange")))
        control = measure(cases[0], self.root)
        shifted = measure(
            next(c for c in cases if c["id"] == "flange-pitch"), self.root
        )
        for k in ("volume_mm3", "area_mm2", "faces"):
            self.assertAlmostEqual(control["facts"][k], shifted["facts"][k])
        self.assertEqual(shifted["structure"], "pass")
        self.assertEqual(shifted["status"], "fail")

    def test_extra_hole_outside_fixtures(self):
        case = next(variants(brief("flange")))
        case["steps"].append(
            {"op": "cut", "id": "spare", "shape": ["z", -12, -12, -1, 8, 2.5]}
        )
        row = measure(case, self.root)
        self.assertEqual(
            row["checks"]["openings:zmin"],
            {"expected": 5, "actual": 6, "status": "fail"},
        )
        self.assertTrue(
            all(
                c["status"] == "pass"
                for k, c in row["checks"].items()
                if k not in ("openings:zmin", "topology", "region:lower_web")
            )
        )
        self.assertEqual(row["status"], "fail")

    def test_off_fixture_tunnels_and_sealed_cavities(self):
        for name, shape in [
            ("manifold", ["y", 24, 12, 10, 14, 1.25]),
            ("clevis", ["z", 39, 3, -1, 22, 0.8]),
            ("flange", ["x", -25, -12, 3, 50, 0.8]),
            ("flange", ["z", -13, 10, 1, 2, 1]),
        ]:
            with self.subTest(name=name, shape=shape):
                case = next(variants(brief(name)))
                case["steps"].append({"op": "cut", "id": "leak", "shape": shape})
                result = measure(case, self.root)
                self.assertEqual(result["structure"], "pass")
                self.assertEqual(result["checks"]["topology"]["status"], "fail")
                self.assertEqual(result["status"], "fail")

    def test_swapped_parameters_wrong_position_and_excess_removal(self):
        for family, change, target in [
            ("clevis", ["box", 0, 9, 6, 6, "$rib_h", "$rib_w"], "rib_core"),
            ("flange", ["z", "$dimple_x", 12, 5, 2, "$dimple_r"], "index_void"),
            (
                "manifold",
                ["box", 6, 0, 4, "$relief_length", "$relief_depth", 11],
                "relief_surround",
            ),
        ]:
            with self.subTest(family=family):
                doc = brief(family)
                doc["program"][-2 if family == "clevis" else -1]["shape"] = change
                case = next(variants(doc))
                result = measure(case, self.root)
                self.assertEqual(result["status"], "fail")
                self.assertEqual(result["checks"]["region:" + target]["status"], "fail")

    def test_failed_probe_never_approves_and_tampering_fails(self):
        c = next(variants(brief("manifold")))
        result = measure(c, self.root, 3.0)
        self.assertGreater(result["mesh"]["elements"], 0)
        path = self.root / "part.step"
        with patch("forge.inspect.occupancy", side_effect=RuntimeError("failed")):
            self.assertEqual(
                inspect_step(path, c["spec"], c["values"])["status"], "unverified"
            )
        before = deepcopy(result["before"])
        before["volume_mm3"] *= 2
        self.assertEqual(
            inspect_step(path, c["spec"], c["values"], before)["structure"], "fail"
        )

    def test_silent_operation_rejected(self):
        c = next(variants(brief("manifold")))
        c["steps"].append(
            {"id": "miss", "shape": ["box", 100, 100, 100, 1, 1, 1], "op": "cut"}
        )
        result = measure(c, self.root, 3.0)
        self.assertEqual(result["status"], "fail")
        self.assertIsNone(result["mesh"])
        self.assertEqual(result["checks"]["effective_steps"]["ineffective"], ["miss"])
