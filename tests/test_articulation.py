import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import articulation, insertion, placement, product
from data_gen.isolation import ROOT
from data_gen.strict import loads

from .test_product import sample


def example(name):
    return loads((ROOT / "examples" / f"{name}.json").read_bytes())


class ArticulationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "result"

    def test_invalid_motion_precedes_kernel(self):
        for edit in (
            {"moving": []},
            {"moving": ["wing", "wing"]},
            {"moving": ["unknown"]},
            {"axis": [0, 0, 0]},
            {"axis": [0, 1, 0]},
            {"minimum_mm": False},
            {"pivot_mm": [239, 0, 0]},
            {"limits_deg": [10, 20]},
            {"limits_deg": [-270, 100]},
            {"limits_deg": [0, 0]},
            {"kind": "screw"},
            {"journals": []},
            {"output": {}},
            {"moving": ["pin"]},
        ):
            recipe = example("aileron")
            recipe["motion"].update(edit)
            with (
                self.subTest(edit=edit),
                patch.object(product, "build") as build,
                self.assertRaises(ValueError),
            ):
                product.run(self.root, recipe)
            build.assert_not_called()
        for axis in ([True, 0, 0], [0, 0, 0], [1, 0]):
            with self.assertRaises(ValueError):
                placement.frame(
                    {"axis": axis, "angle_deg": 10, "offset_mm": [0, 0, 0]}, {}
                )

    def test_intermediate_collision_and_rigid_group(self):
        # Both endpoints clear: moving washers at z=0 and 24 move by 20 mm,
        # passing through the fixed one at z=12. Refuse the first clash.
        recipe = sample()
        recipe["dimensions"]["copies"] = 3
        recipe["motion"] = {
            "kind": "prismatic",
            "axis": [0, 0, 1],
            "moving": ["spacer_0", "spacer_2"],
            "limits_mm": [0, 20],
            "minimum_mm": 0.25,
        }
        with self.assertRaisesRegex(ValueError, "sweep interference"):
            product.run(self.root, recipe)
        self.assertFalse(self.root.exists())
        recipe["motion"]["limits_mm"] = [-4, 4]
        row = product.run(self.root, recipe)
        self.assertEqual(row["motion"]["paths"], 4)
        data = self.root / "paths.json"
        data.write_bytes(data.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "changed installation evidence"):
            product.run(self.root, recipe, replay=True)

    def test_airfoil_pin_and_two_sided_limits(self):
        recipe = example("aileron")
        report = product.run(self.root, recipe)
        self.assertEqual(report["motion"]["journals"], 3)
        down, up = report["motion"]["displacements_mm"]
        self.assertAlmostEqual(down, -22.06660775, places=5)
        self.assertAlmostEqual(up, 29.93916800, places=5)
        self.assertGreater(report["motion"]["lower_bound_mm"], 0.1)
        paths = loads((self.root / "paths.json").read_bytes())
        self.assertEqual(len(paths), 4)
        self.assertEqual(
            [p["relative_plan"]["part"] for p in paths],
            ["aileron", "aileron", "pin", "pin"],
        )
        for path in paths:
            plan = path["relative_plan"] | {
                "radius_bound_mm": path["result"]["radius_bound_mm"]
            }
            self.assertEqual(
                insertion.verify(path["samples"], plan, 0.1)["status"], "clear"
            )
            with self.assertRaises(ValueError):
                insertion.verify(path["samples"][:-1], plan, 0.1)
        report = loads((self.root / "product.json").read_bytes())
        self.assertEqual(
            [round(x["minimum_overlap_mm"], 4) for x in report["motion"]["journals"]],
            [12, 213, 12],
        )
        for i in range(2):
            self.assertTrue((self.root / f"limit-{i}.step").is_file())
        with self.assertRaisesRegex(ValueError, "displacement"):
            articulation._travel(
                report["motion"]["contract"]["output"],
                report["assembly"],
                report["motion"]["limits"][::-1],
            )

    def test_carriage_with_rotated_local_guides(self):
        recipe = example("guide-carriage")
        result = product.run(self.root, recipe)
        for actual, expected in zip(
            result["motion"]["displacements_mm"], [-24, 24], strict=True
        ):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(result["motion"]["paths"], 4)
        report = loads((self.root / "product.json").read_bytes())
        for i, x in enumerate((-24, 24)):
            pose = report["motion"]["limits"][i]["placements"]["slide"]["facts"]
            self.assertAlmostEqual(pose["center_mm"][0], x)
        self.assertAlmostEqual(
            report["motion"]["journals"][0]["minimum_overlap_mm"], 36
        )
        self.assertEqual(
            report["members"]["guide_0"]["bounds"],
            report["members"]["guide_1"]["bounds"],
        )
        guide = report["assembly"]["placements"]["guide_1"]["facts"]
        self.assertAlmostEqual(guide["bounds"][0], -56)
        self.assertAlmostEqual(guide["center_mm"][1], 23)
        bad = deepcopy(guide)
        bad["inertia_mm5"][1] += 1e5
        with self.assertRaisesRegex(ValueError, "inertia"):
            placement.validate(guide, bad, [])

    def test_engagement_counts_slide_overtravel_and_reused_walls(self):
        recipe = example("guide-carriage")
        motion = product._layout(recipe, {"stroke": 42})[2]
        shaft = {
            "axis": "x",
            "inward": False,
            "radius_mm": 6,
            "rims_mm": [[-56, -23, 0], [56, -23, 0]],
            "area_mm2": math.tau * 6 * 112,
        }
        bore = {
            "axis": "x",
            "inward": True,
            "radius_mm": 6.25,
            "rims_mm": [[-18, -23, 0], [18, -23, 0]],
            "area_mm2": math.tau * 6.25 * 36,
        }

        def measure(a, b, names, item):
            return articulation.journal.assess(item, [shaft], [bore])

        dummy = {k: b"" for k in ("guide_0", "guide_1", "slide")}
        with patch.object(articulation.journal, "check", side_effect=measure):
            with self.assertRaisesRegex(ValueError, "journal rejected"):
                articulation._engagement(dummy, motion)
            motion = product._layout(recipe)[2]
            motion["journals"][1] = motion["journals"][0]
            with self.assertRaisesRegex(ValueError, "reused"):
                articulation._engagement(dummy, motion)
