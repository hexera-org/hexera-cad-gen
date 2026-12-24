import math
import unittest
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen import bezier, ledger
from data_gen.cad import product
from data_gen.isolation import ROOT
from data_gen.strict import loads
from ops import vehicle_checks, vehicle_pilot


def sample():
    return {
        "dimensions": {"pitch": 12, "copies": 2},
        "parts": [
            {
                "name": "spacer",
                "count": "$copies",
                "bounds": [-8, -8, "=station*pitch", 8, 8, "=station*pitch+4"],
                "program": [
                    {
                        "id": "body",
                        "op": "add",
                        "shape": ["ring_z", 0, 0, "=station*pitch", 4, 4, 8],
                    }
                ],
                "regions": [
                    {
                        "id": "wall",
                        "expect": "material",
                        "shape": ["ring_z", 0, 0, "=station*pitch", 4, 5, 7],
                    }
                ],
            }
        ],
    }


class ProductTests(unittest.TestCase):
    def test_derived_dimension_graph(self):
        recipe = sample()
        recipe["dimensions"] = {
            "pitch": "=step+gap",
            "gap": "$clearance",
            "step": "=2*width",
            "width": 5,
            "clearance": 2,
            "copies": 2,
        }
        self.assertEqual(product.expand(recipe), product.expand(sample()))
        self.assertEqual(
            product.expand(recipe, {"width": 7}),
            product.expand(sample(), {"pitch": 16}),
        )
        with self.assertRaisesRegex(ValueError, "derived"):
            product.expand(recipe, {"pitch": 17})
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "study"
            result = product.run(root, recipe, overrides={"width": 7})
            self.assertEqual(
                product.run(root, recipe, overrides={"width": 7}, replay=True),
                {**result, "replayed": True},
            )
            self.assertEqual(loads((root / "recipe.json").read_bytes()), recipe)

    def test_derived_inputs_bounded_even_if_unused(self):
        for expr in (
            "=bad",
            "=$pitch",
            "=1/0",
            "=pitch*1000",
            "=station",
            "=idx",
            "=sqrt(2)",
            "=b",
            "=1+",
            "$unknown",
        ):
            recipe = sample()
            recipe["dimensions"].update(bad=expr, b="$bad")
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                product.expand(recipe)
        recipe = sample()
        recipe["dimensions"]["pitch"] = "=4/denominator"
        recipe["dimensions"]["denominator"] = 1
        with self.assertRaises(ValueError):
            product.expand(recipe, {"denominator": 0})

    def test_clash_and_contact_publish_nothing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "rejected"
            for pitch in (2, 4):
                with self.assertRaisesRegex(ValueError, "interface"):
                    product.run(root, sample(), overrides={"pitch": pitch})
                self.assertFalse(root.exists())

    def test_curved_stations_replay(self):
        recipe = loads((ROOT / "examples/foil-stations.json").read_bytes())
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "master"
            product.run(root, recipe)
            _, members = vehicle_checks.records(root)
            record = members["master"]
            self.assertEqual(
                record["brep"]["surface_counts"], {"BSpline surface": 14, "Plane": 2}
            )
            self.assertEqual(record["operations"][0]["shape"][10:12], [19, 3])
            for edits in ({"twist": 46}, {"tip": 0}, {"span": -1}):
                with self.assertRaises(ValueError):
                    product.expand(recipe, edits)

    def test_stationary_distance_and_intruding_bell(self):
        self.assertAlmostEqual(
            vehicle_checks._curve_distance([[0, 0], [0, 1], [1, 1], [1, 0]], [0.5, 1]),
            0.25,
        )
        graph = {
            "edges": [
                {"curve": "Circle", "length_mm": math.tau * r} for r in (105, 155.3)
            ],
            "faces": [
                {
                    "surface": "Plane",
                    "centroid_mm": [0, 0, 25],
                    "normal": [0, 0, 1],
                    "loops": [[1], [0]],
                    "area_mm2": math.pi * (155.3**2 - 105**2),
                }
            ],
        }
        self.assertAlmostEqual(vehicle_checks.track({"brep": graph}, 25)[0], 105)
        graph["faces"][0]["loops"][1].append(0)
        with self.assertRaisesRegex(ValueError, "interrupted"):
            vehicle_checks.track({"brep": graph}, 25)

    def test_shared_stations_and_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "study"
            recipe = sample()
            overrides = {"pitch": 16, "copies": 3}
            result = product.run(root, recipe, overrides=overrides)
            self.assertEqual(result["members"], 3)
            self.assertEqual(
                product.run(root, recipe, overrides=overrides, replay=True),
                {**result, "replayed": True},
            )
            self.assertEqual(
                product.expand(recipe, overrides)["spacer_2"][0][0]["shape"][3], 32
            )
            (root / "spacer_2/model.step").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "changed product"):
                product.run(root, recipe, overrides=overrides, replay=True)

    def test_bad_references_rejected_before_build(self):
        for changes in (
            {"copies": 0},
            {"copies": 25},
            {"copies": True},
            {"pitch": float("inf")},
            {"unknown": 1},
        ):
            with self.assertRaises(ValueError):
                product.expand(sample(), changes)
        recipe = sample()
        recipe["parts"][0]["name"] = "../bad"
        with self.assertRaises((ValueError, ledger.Halt)):
            product.expand(recipe)
        with patch.object(vehicle_pilot.mount_concepts, "_collect") as send:
            for flag, cents in ((False, 52), (True, 52.0), (1, 52), (True, 53)):
                with self.assertRaises(ValueError):
                    vehicle_pilot.run(Path("unused"), consent=flag, cents=cents)
            send.assert_not_called()

    def test_airfoil_shape_tangents_and_thickness(self):
        for chord, ratio in ((406.4, 0.12), (260, 0.15), (500, 0.09)):
            points = product._profile(chord, ratio)
            edges = bezier.parse(["bezier", 0, 0, 0, 4, 19, *points])[0]
            self.assertEqual(len(edges), 7)
            for prev, edge in pairwise(edges[:6]):
                a, b = prev[-1] - prev[-2], edge[1] - edge[0]
                self.assertAlmostEqual(
                    float(a @ b) / (math.hypot(*a) * math.hypot(*b)), 1
                )
            t = np.linspace(0, 1, 201)
            for edge in edges[:6]:
                x, y = (
                    np.stack(
                        [(1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3],
                        axis=1,
                    )
                    @ edge
                    / chord
                ).T
                target = (
                    5
                    * ratio
                    * (
                        0.2969 * np.sqrt(x)
                        - 0.126 * x
                        - 0.3516 * x * x
                        + 0.2843 * x**3
                        - 0.1015 * x**4
                    )
                )
                self.assertLess(float(np.max(abs(abs(y) - target))), 1.1e-5)

    def test_bounded_pattern_intermediates(self):
        scalar = product.language.scalar
        step = {"repeat": "$count", "shape": ["rotbox", "=360*idx/count-180"]}
        angle = product._expand(step, {})["shape"][1]
        self.assertAlmostEqual(scalar(angle, {"idx": 28, "count": 30}, set()), 156)
        for formula in (
            "=360*28",
            "=10000*10000*2/10000/2",
            "=sin(360*28)",
            "=10001/2",
        ):
            with self.assertRaises(ValueError):
                scalar(formula, {}, set())
