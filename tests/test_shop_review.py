import unittest

from data_gen.cad import process_plan, step_dimensions


class ShopTests(unittest.TestCase):
    def test_unmachined_floor(self):
        for radius, diameter in [(3.44, 0), (4.346, 1.092)]:
            before = process_plan.swept(radius, 3.8, 0.005, center=False)
            self.assertAlmostEqual(before["floor_core_diameter_mm"], diameter)
            self.assertEqual(before["remaining_mm3"] > 0.01, diameter > 0)
            after = process_plan.swept(radius, 3.8, 0.005)
            self.assertAlmostEqual(after["removed_mm3"], after["target_mm3"])
            self.assertAlmostEqual(after["remaining_mm3"], 0)
            self.assertAlmostEqual(after["gouge_mm3"], 0)

    def test_no_fallback_for_unknown_schema(self):
        with self.assertRaises(ValueError):
            step_dimensions.annotate(b"unknown", "plate", 4)
        with self.assertRaises(ValueError):
            step_dimensions.entities("#3=X();\n#3=Y();")
