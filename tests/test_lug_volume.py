import math
import unittest

import numpy as np

from data_gen.cad import lug_volume as volume
from ops import design_revision


class VolumeTests(unittest.TestCase):
    def test_constant_strain_and_rigid_patch(self):
        xyz, cells, *_ = volume.prism(3.4, 12)
        k, _, v = volume.stiffness(xyz, cells, 70000, 0.3)
        rigid = (np.cross(xyz, [1.0, 2.0, 3.0]) + [4, 5, 6]).ravel()
        self.assertLess(abs(k @ rigid).max(), 1e-6)
        strain = (xyz * np.array([1.0, -0.3, -0.3])).ravel()
        self.assertAlmostEqual(float(strain @ k @ strain) / v, 70000, places=5)
        with self.assertRaisesRegex(ValueError, "collapsed"):
            volume.stiffness(xyz, np.array([[0, 0, 0, 0]]), 70000, 0.3)

    def test_unilateral_reaction_and_load_share(self):
        c, normals, area, _ = volume.compliance(3.4, 12)
        self.assertAlmostEqual(sum(area), math.tau * 3.4 * 3.01)
        self.assertEqual(
            volume.contact(c, normals, area, 0.03, 0.04, 4375)["reaction_n"], 0
        )
        for family, arm, torque in [("00", 19.7, 2.4), ("03", 24.5, 14)]:
            result = volume.screen(design_revision.PROFILES[family], arm, torque, 1.5)
            self.assertTrue(result["travel_refined"])
            self.assertFalse(result["manufacturing_qualified"])
            for mesh in result["meshes"]:
                self.assertLess(mesh["balance_error"], 1e-7)
                for name, row in mesh["cases"].items():
                    self.assertAlmostEqual(
                        row["max_share"], 0.5 if "centered" in name else 1.0, places=5
                    )
                    self.assertAlmostEqual(
                        sum(c["reaction_n"] for c in row["contacts"]) * arm / 1000,
                        torque * 1.5,
                        places=5,
                    )
