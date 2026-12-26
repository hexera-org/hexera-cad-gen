import unittest

import numpy as np

from data_gen.cad.assembly_volume_worker import reduce_solid
from ops.assembly_contact import equilibrium


class AssemblyContactTests(unittest.TestCase):
    def test_tetrahedron_patch(self):
        xyz = np.vstack([np.zeros(3), np.eye(3)])
        k, volume = reduce_solid(
            xyz, np.array([[0, 1, 2, 3]]), np.zeros(3), np.ones(3), 2
        )
        self.assertAlmostEqual(volume, 1 / 6)
        rigid = np.zeros(30)
        rigid[:3] = [1, 2, 3]
        rigid[4], rigid[6] = 1, -1
        self.assertLess(np.linalg.norm(k @ rigid), 1e-12)
        strain = np.zeros(30)
        strain[[3, 7, 11]] = [1, -0.3, -0.3]
        self.assertAlmostEqual(float(strain @ k @ strain), volume)

    def test_complementarity_and_reversal(self):
        for load in (0.05, 1.0, -1.0):
            x, r, _, err = equilibrium(
                np.eye(1),
                np.array([[1.0], [-1.0]]),
                np.array([0.1, 0.1]),
                np.array([9.0, 9.0]),
                np.array([load]),
                np.ones(2, bool),
            )
            self.assertLess(err, 1e-6)
            self.assertAlmostEqual(float(x[0] + r[0] - r[1]), load)
            self.assertTrue(np.all(r >= 0))
            self.assertAlmostEqual(
                float(x[0]), load if abs(load) < 0.1 else 0.19 * load
            )
