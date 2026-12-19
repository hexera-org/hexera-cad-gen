import math
import unittest

import gmsh
import numpy as np

from designs import ACTIONS, DESIGNS, SIZES, construct, plan
from elasticity import solve, stiffness
from generate import execute


class Mechanics(unittest.TestCase):
    def test_uniaxial_patch(self):
        # Unit cube, Poisson zero: exact solution u_x = F*x/E even on this coarse mesh.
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
        result = solve(
            xyz, cells, ends, 1, 1, {"force": [10, 0, 0], "young": 1000, "poisson": 0}
        )
        self.assertAlmostEqual(result["compliance_nmm"], 0.1)
        self.assertAlmostEqual(result["energy_nmm"], 0.05)
        self.assertAlmostEqual(result["max_displacement_mm"], 0.01)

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
