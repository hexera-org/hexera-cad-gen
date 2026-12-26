import math
import unittest

from ops import taper_probe as probe


class TaperProbeTests(unittest.TestCase):
    def test_mirror_symmetry_zero_and_cubic_scaling(self):
        for f in (probe.volume, probe.angular_volume):
            self.assertAlmostEqual(f(9, 4.49, 0.025, 0, 128), 0, places=10)
            v = f(9, 4.49, 0.025, 0.25, 512)
            self.assertAlmostEqual(v, 2.648, places=3)
            self.assertAlmostEqual(v, f(9, 4.49, 0.025, -0.25, 512), places=10)
            self.assertAlmostEqual(v, 8 * f(4.5, 2.245, 0.025, 0.25, 512), places=10)
            with self.assertRaisesRegex(ValueError, "unsupported"):
                f(9, 4.49, 0.025, 0.25, 999999)

    def test_cylinder_small_angle_derivative(self):
        # Limiting volume per radian of a transverse cylindrical pin:
        # integrate 2*(shaft² - pin² + z²) over the positive half height.
        expected = 2 * (6**2 * 2 - 2 * 2**3 / 3)
        for f in (probe.volume, probe.angular_volume):
            v = f(6, 2, 0, 0.01, 512)
            self.assertAlmostEqual(v / math.radians(0.01), expected, delta=0.2)

    def test_signed_margin_rejects_void(self):
        pose = {"pin_local_mm": [4.8, 4.3595280577166085, 16.0]}
        args = (pose, (9, 4.49, 0.025), 16.0)
        self.assertGreater(
            min(probe.margins({"world_mm": [4.7809323382, 4.3804304427, 16.0]}, *args)),
            0.009,
        )
        self.assertLess(min(probe.margins({"world_mm": [4.8, 0, 16.0]}, *args)), 0)

    def test_surface_profile_binding(self):
        cone = [-16, 0, 16, -1, 0, 0, 4.89, math.atan(0.025)]
        request = {
            "half_length_mm": 16,
            "z_mm": 16,
            "small_radius_mm": 4.09,
            "slope": 0.025,
        }
        geometry = {
            "pin": {"Cone": [cone], "Plane": [[1, 0, 0, -16], [1, 0, 0, 16]]},
            "shaft": {
                "Cylinder": [[0, 0, -20, 0, 0, 1, 9]],
                "Cone": [cone.copy()],
                "Plane": [[0, 0, 1, 20], [0, 0, 1, -24]],
            },
        }
        self.assertEqual(probe.profile(geometry, request), (9, 4.49, 0.025))
        cone[6] += 0.01
        with self.assertRaisesRegex(ValueError, "changed cone"):
            probe.profile(geometry, request)
