import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import numpy as np

from forge.archive import archive, check_evidence, check_mesh_audit
from forge.mesh import audit_arrays
from forge.run import campaign
from forge.strict import loads
from test_forge import brief


class MeshAudit(unittest.TestCase):
    def setUp(self):
        self.points = np.vstack([np.zeros(3), np.eye(3)])
        self.cells = np.array([[0, 1, 2, 3]])
        self.skin = np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]])
        self.cad = {
            "volume_mm3": 1 / 6,
            "center_mm": [0.25] * 3,
            "shells": 1,
            "boundary_euler": 2,
            "bounds": [0, 0, 0, 1, 1, 1],
        }

    def test_orientation_and_boundary(self):
        p, c, s = self.points, self.cells, self.skin
        self.assertEqual(
            audit_arrays(p, c, np.roll(s[::-1], 1, axis=1), self.cad)["status"], "pass"
        )
        for points, cells, skin in [
            (p, c, s[::-1, ::-1]),
            (p, c, s[:-1]),
            (p, c, np.vstack([s, s[0]])),
            (p, c[:, [0, 2, 1, 3]], s),
            (p, np.vstack([c, c]), s),
            (p + 100, c, s),
            (np.vstack([p, p[0]]), c, s),
            (np.vstack([p, [1, 1, 1]]), c, s),
        ]:
            with self.subTest(cells=cells, skin=skin), self.assertRaises(ValueError):
                audit_arrays(points, cells, skin, self.cad)

    def test_disconnected_and_overlapping_tets(self):
        with self.assertRaisesRegex(ValueError, "disconnected"):
            audit_arrays(
                np.vstack([self.points, self.points + 2]),
                np.vstack([self.cells, self.cells + 4]),
                np.vstack([self.skin, self.skin + 4]),
                self.cad,
            )
        with self.assertRaisesRegex(ValueError, "shared orientation"):
            audit_arrays(
                np.vstack([self.points, [0, 0, 2]]),
                np.array([[0, 1, 2, 3], [0, 1, 2, 4]]),
                self.skin,
                self.cad,
            )

    def test_review_is_not_a_cad_rejection(self):
        doc = brief("manifold")
        doc["parameters"] = {"relief_length": [8, 10], "relief_depth": [2]}
        doc["edits"] = [doc["edits"][0], doc["edits"][2]]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "run"
            result = campaign([doc], folder, workers=2, mesh_size=15)
            family = result["families"]["manifold"]
            self.assertFalse(family["qualified"])
            self.assertEqual(family["errors"], [])
            self.assertIn("manifold-nominal", family["mesh_review"])
            row = loads((folder / "rows.jsonl").read_text().splitlines()[0])
            self.assertEqual(row["status"], "pass")
            self.assertGreater(row["mesh"]["audit"]["relative_volume_error"], 0.01)
            archive(folder, Path(tmp) / "coarse.zip")
            case = loads((folder / "manifest.json").read_text())["cases"][0]
            for path, k, value in [
                (("mesh",), "elements", True),
                (("checks", "region:main"), "occupied_fraction", 1.0),
                (("checks", "region:main"), "fixture_mm3", 0),
                (("trace", 1), "delta_mm3", 0.0),
                (("trace", 2), "effective", False),
                (("facts",), "boundary_euler", 42),
            ]:
                forged = deepcopy(row)
                change = forged
                for field in path:
                    change = change[field]
                change[k] = value
                with self.subTest(field=k), self.assertRaises(ValueError):
                    check_evidence(case, forged, 15)
            row["mesh"]["audit"]["status"] = "pass"
            with self.assertRaisesRegex(ValueError, "inconsistent mesh audit"):
                check_mesh_audit(row["mesh"], row["facts"])
