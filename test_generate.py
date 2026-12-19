import math
import unittest

import gmsh
import numpy as np

from designs import ACTIONS, DESIGNS, SIZES, construct, plan
from elasticity import solve, stiffness
from generate import execute


class Mechanics(unittest.TestCase):
    def cube(self):
        xyz = np.array(
            [
                [0, 0, 0],
                [1, 0, 0],
                [1, 1, 0],
                [0, 1, 0],
                [0, 0, 1],
                [1, 0, 1],
                [1, 1, 1],
                [0, 1, 1],
            ],
            dtype=float,
        )
        cells = np.array(
            [[0, i, j, 6] for i, j in [(1, 2), (2, 3), (3, 7), (7, 4), (4, 5), (5, 1)]]
        )
        ends = np.array([[0, 3, 7], [0, 7, 4], [1, 2, 6], [1, 6, 5]])
        return xyz, cells, ends

    def test_uniaxial_patch(self):
        # Unit cube, Poisson zero: exact solution u_x = F*x/E even on this coarse mesh.
        xyz, cells, ends = self.cube()
        result = solve(
            xyz, cells, ends, 1, 1, {"force": [10, 0, 0], "young": 1000, "poisson": 0}
        )
        self.assertAlmostEqual(result["compliance_nmm"], 0.1)
        self.assertAlmostEqual(result["energy_nmm"], 0.05)
        self.assertAlmostEqual(result["max_displacement_mm"], 0.01)
        self.assertLess(result["relative_moment_imbalance"], 1e-12)

    def test_equal_area_wrong_boundary_is_not_a_valid_load(self):
        xyz, cells, ends = self.cube()
        setup = {"force": [10, 0, 0], "young": 1000, "poisson": 0}
        for wrong in (
            ends[[0, 0, 2, 3]],
            ends[[0, 1, 2, 2]],
            np.array([[0, 3, 7], [0, 7, 4], [1, 2, 5], [5, 2, 6]]),
        ):
            with self.assertRaisesRegex(ValueError, "duplicate|boundary"):
                solve(xyz, cells, wrong, 1, 1, setup)
        self.assertAlmostEqual(
            solve(xyz, cells, ends[::-1, ::-1], 1, 1, setup)["compliance_nmm"], 0.1
        )
        for force in ([0, 0, 0], [1, 2], [1, float("nan"), 0]):
            with self.assertRaises(ValueError):
                solve(xyz, cells, ends, 1, 1, {**setup, "force": force})

    def test_skew_affine_energy_and_rigid_motion(self):
        # Closed-form isotropic strain energy on a skew parallelepiped.
        xyz, cells, _ = self.cube()
        transform = np.array([[2, 0.25, 0.3], [0.4, 1.8, 0.1], [0, 0.2, 1.3]])
        xyz = xyz @ transform
        young, nu = 71000, 0.31
        k, volume = stiffness(xyz, cells, young, nu)
        self.assertAlmostEqual(volume, np.linalg.det(transform))
        field = np.array(
            [[0.004, 0.001, -0.005], [0.003, -0.002, 0.004], [0.001, 0.006, 0.005]]
        )
        strain = (field + field.T) / 2
        shear = young / (2 * (1 + nu))
        bulk = young / (3 * (1 - 2 * nu))
        dev = strain - np.eye(3) * np.trace(strain) / 3
        expected = volume * (shear * np.sum(dev**2) + bulk * np.trace(strain) ** 2 / 2)
        u = (xyz @ field).ravel()
        self.assertAlmostEqual(float(u @ (k @ u)) / 2, expected, places=10)
        rigid = (xyz @ (field - field.T) + [0.01, -0.02, 0.03]).ravel()
        np.testing.assert_allclose(k @ rigid, 0, atol=1e-10)

    def test_inverted_tet(self):
        with self.assertRaises(ValueError):
            stiffness(
                np.vstack([np.zeros(3), np.eye(3)]), np.array([[0, 2, 1, 3]]), 1, 0.3
            )


class Cohort(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gmsh.initialize([], readConfigFiles=False)
        gmsh.option.setNumber("General.Terminal", 0)

    @classmethod
    def tearDownClass(cls):
        gmsh.finalize()

    def test_volume_and_pairing(self):
        for d in DESIGNS:
            volumes = {}
            for a in ACTIONS:
                gmsh.clear()
                gmsh.model.add(d.family)
                volumes[a] = construct(d, a)["volume_mm3"]
            self.assertAlmostEqual(volumes["keep"], volumes["shift"])
            self.assertAlmostEqual(
                volumes["suppress"] - volumes["keep"], math.pi * d.radius**2 * d.depth
            )
            self.assertEqual(
                len({plan(d, a, h)["group"] for h in SIZES for a in ACTIONS}),
                len(SIZES),
            )

    def test_measured_row(self):
        row = execute(DESIGNS[0], "shift", 3.0)
        self.assertEqual(row["status"], "ok", row["error"])
        self.assertAlmostEqual(
            row["physics"]["integrated_volume_mm3"], row["mesh"]["volume_mm3"]
        )
        self.assertGreater(row["mesh"]["min_sicn"], 0)
