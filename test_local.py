import unittest
from copy import deepcopy

import numpy as np

from forge.local import clipped_groups, closest_to_axis, margin, screen, validate_screen


class LocalWitness(unittest.TestCase):
    def setUp(self):
        self.points = np.array([[0.0, 1, 0], [1, 0, 0], [1, 1, 1], [1, 1, -1]])
        self.cells = np.array([[0, 1, 2, 3]])
        self.surface = np.array([[0, 1, 2], [1, 2, 3], [0, 2, 3], [0, 1, 3]])
        self.case = {
            "values": {},
            "spec": {
                "bounds": [0, 0, -1, 1, 1, 1],
                "regions": [
                    {"id": "shaft", "shape": ["z", 0, 0, -2, 4, 0.9], "expect": "void"},
                    {
                        "id": "seat",
                        "shape": ["box", 0.1, 0.1, -0.1, 0.8, 0.8, 0.2],
                        "expect": "material",
                    },
                ],
            },
        }
        self.mesh = {"elements": 1, "audit": {"boundary_triangles": 4}}

    def run_screen(self):
        result = screen(self.points, self.cells, self.surface, **self.case)
        validate_screen(result, self.case, self.mesh)
        return result

    def test_inside_tet_not_just_vertices(self):
        self.assertTrue((np.linalg.norm(self.points[:, :2], axis=1) >= 1).all())
        result = self.run_screen()
        self.assertEqual(result["status"], "review")
        self.assertGreater(result["regions"]["shaft"]["depth_mm"], 0.15)
        self.assertEqual(result["regions"]["seat"]["witness"]["entity"], "triangle")
        for field, value in [("depth_mm", 0.0), ("witness", None), ("samples", 1)]:
            corrupted = deepcopy(result)
            corrupted["regions"]["shaft"][field] = value
            with self.assertRaises(ValueError):
                validate_screen(corrupted, self.case, self.mesh)

    def test_exclusions_and_contact(self):
        self.case["spec"]["regions"][0]["except"] = [["z", 0, 0, -2, 4, 0.89]]
        self.case["spec"]["regions"][1]["shape"] = ["box", 0, 0, -1, 0.5, 0.5, 2]
        self.assertEqual(self.run_screen()["status"], "no_witness")

    def test_axes_ends_and_rings(self):
        for i, axis in enumerate("xyz"):
            points = np.roll(
                [[0.5, 0, 0], [0.5, 0.75, 0], [0.5, 1, 0], [2, 0.75, 0]], i, axis=1
            )
            np.testing.assert_allclose(
                margin(points, ["ring_" + axis, 0, 0, 0, 1, 0.5, 1]),
                [-0.5, 0.25, 0, -1],
            )

    def test_full_projection_beats_sparse_samples(self):
        self.case["spec"]["regions"] = self.case["spec"]["regions"][:1]
        self.case["spec"]["regions"][0]["shape"][-1] = 0.708
        r = self.run_screen()["regions"]["shaft"]
        self.assertAlmostEqual(r["minimum_radius_mm"], 2**-0.5)
        self.assertGreater(r["radial_intrusion_mm"], 0.0)
        self.assertIsNotNone(r["witness"])
        self.assertEqual(r["axial_cells"], 1)
        result = self.run_screen()
        del result["regions"]["shaft"]["minimum_radius_mm"]
        with self.assertRaises(ValueError):
            validate_screen(result, self.case, self.mesh)

    def test_axis_crosses_face_interior(self):
        p = np.array([[[-1, -1, 0], [1, -1, 0], [0, 2, 0], [1, 1, 2]]], dtype=float)
        for axis in range(3):
            radius, index, xyz = closest_to_axis(
                np.roll(p, axis - 2, axis=2), axis, [0, 0, 0]
            )
            self.assertEqual(index, 0)
            self.assertEqual(radius, 0)
            np.testing.assert_allclose(np.delete(xyz, axis), [0, 0], atol=1e-12)

    def test_oblique_projection_is_rotation_invariant(self):
        self.case["spec"]["bounds"] = [-10, -10, -10, 10, 10, 10]
        self.case["spec"]["regions"] = self.case["spec"]["regions"][:1]
        self.case["spec"]["regions"][0]["shape"] = [
            "cylinder",
            -1.2,
            0,
            -1.6,
            2.4,
            0,
            3.2,
            0.708,
        ]
        self.points = self.points @ np.array([[0.8, 0, -0.6], [0, 1, 0], [0.6, 0, 0.8]])
        report = self.run_screen()["regions"]["shaft"]
        self.assertAlmostEqual(report["minimum_radius_mm"], 2**-0.5)
        self.assertIsNotNone(report["witness"])

    def test_short_bore_clips_tet_at_both_caps(self):
        # Near-axis apex below the probe. At its first cap x>=0.5 and
        # material between the caps contains no original tetrahedron vertices.
        t = np.array([[[0.0, 0, 0], [1, -1, 1], [1, 1, 1], [2, 0, 1]]])
        ids, clipped = next(clipped_groups(t, 2, 0.5, 0.6))
        self.assertEqual(ids.tolist(), [0])
        r, _, p = closest_to_axis(clipped, 2, [0, 0, 0])
        self.assertAlmostEqual(r, 0.5)
        np.testing.assert_allclose(p, [0.5, 0, 0.5])
        self.assertEqual(list(clipped_groups(t, 2, 1.0, 2.0)), [])
