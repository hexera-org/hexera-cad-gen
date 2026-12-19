import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import numpy as np

from forge.cases import variants
from forge.containment import check
from forge.policy import experiment
from forge.run import attempt
from forge.strict import key, loads
from forge.transitions import pre_edit


class ReverseFixtures(unittest.TestCase):
    def test_absent_material_and_enclosed_void(self):
        points = np.vstack((np.zeros(3), np.eye(3)))
        cells = np.array([[0, 1, 2, 3]])
        skin = np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]])
        for shape, want, status in [
            (["box", 0.75, 0.75, 0.75, 0.05, 0.05, 0.05], "material", "review"),
            (["rotbox", 0.15, 0.15, 0.1, 0.05, 0.05, 0.05, 25], "void", "review"),
            (["box", 0.1, 0.1, 0.1, 0.05, 0.05, 0.05], "material", "pass"),
            (["box", 0.1, 0.1, 0.1, 0.8, 0.8, 0.8], "material", "review"),
            (["z", 0.2, 0.2, 0.1, 0.05, 0.02], "material", "pass"),
            (["ring_z", 0.2, 0.2, 0.1, 0.05, 0.02, 0.03], "material", "pass"),
            (["ring_z", 0.8, 0.8, 0.5, 0.05, 0.02, 0.03], "material", "review"),
            (["frustum", 0, 0, 0, 0, 0, 1, 1, 2], "material", "unverified"),
        ]:
            spec = {
                "bounds": [0, 0, 0, 1, 1, 1],
                "regions": [{"id": "gauge", "shape": shape, "expect": want}],
            }
            with self.subTest(shape=shape):
                self.assertEqual(check(points, cells, skin, spec, {})["status"], status)

    def test_missing_rim_and_omitted_public_constraint(self):
        original = loads((Path(__file__).parent / "pilot/bleed.json").read_bytes())
        original_cases = list(variants(original))

        def inputs(cases):
            return pre_edit(
                cases[0],
                cases[5],
                {},
                experiment(6.0, True),
                original["spec"],
                version=6,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = attempt(original_cases[5], root, 30, 6.0, True)
            self.assertEqual(base["eligibility"], "screened")
            for name, shape in [
                ("pad", ["box", -19.96, -1, 0.1, 0.06, 2, 1.4]),
                ("guard", ["box", -19.9, -1, 0, 1, 2, 2]),
            ]:
                doc = deepcopy(original)
                doc["spec"]["parameter_regions"].append(
                    {"id": name, "expect": "material", "shape": shape}
                )
                cases = list(variants(doc))
                row = attempt({**cases[5], "id": name}, root, 30, 6.0, True)
                self.assertEqual(row["status"], "pass")
                self.assertEqual(row["mesh_sha256"], base["mesh_sha256"])
                self.assertEqual(row["eligibility"], "review")
                if name == "pad":
                    self.assertEqual(
                        row["mesh"]["audit"]["local"]["status"], "no_witness"
                    )
                    self.assertFalse(
                        row["mesh"]["audit"]["containment"]["regions"][name]["in_mesh"]
                    )
                self.assertNotEqual(key(inputs(cases)), key(inputs(original_cases)))
                self.assertNotIn("target", inputs(cases))
                self.assertEqual(
                    inputs(cases)["constraints"]["mesh_required"][-3:],
                    [False, False, True],
                )
