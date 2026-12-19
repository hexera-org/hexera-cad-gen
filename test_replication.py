import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import numpy as np

from forge.cases import variants
from forge.local import margin
from forge.replication import ARMS, ROTATION, decision, observe, placed, transform
from forge.run import attempt
from forge.strict import loads
from test_studio import studio


class Replication(unittest.TestCase):
    def test_rigid_motion_preserves_primitive_margin(self):
        rng = np.random.default_rng(665)
        points = rng.uniform(-4, 9, size=(500, 3))
        shapes = [
            ["box", 1, 2, 3, 4, 5, 6],
            ["rotbox", 1, 2, 3, 4, 5, 6, 163],
            ["cylinder", 1, 2, 3, 4, -1, 2, 3],
            ["frustum", 1, 2, 3, 4, -1, 2, 3, 2],
        ]
        for axis in "xyz":
            shapes.extend([[axis, 1, 2, 3, 5, 3], ["ring_" + axis, 1, 2, 3, 5, 1, 3]])
        for arm, moved in [
            ("translate_x100", points + [100, 0, 0]),
            ("rotate_z90", points @ ROTATION.T),
        ]:
            for shape in shapes:
                np.testing.assert_allclose(
                    margin(points, shape),
                    margin(moved, transform(shape, arm)),
                    atol=1e-12,
                )

    def test_rotate_parameter_region_exclusion_and_openings(self):
        doc = loads((Path(__file__).parent / "pilot/return_line.json").read_bytes())
        case = next(variants(doc))
        saved = deepcopy(case)
        rotated = placed(case, "rotate_z90")
        self.assertEqual(case, saved)
        self.assertEqual(rotated["spec"]["openings"], {"ymin": 2, "ymax": 2})
        self.assertEqual(
            rotated["spec"]["regions"][-1]["except"][-1],
            ["y", -4.11057, 0, 18.232401, 34, case["values"]["feed_r"]],
        )
        self.assertEqual(rotated["child"], case["child"])

    def test_real_panel_abstains_on_flip_failure_or_incomplete_evidence(self):
        case = next(variants(studio("shoe")))
        panel = []
        with tempfile.TemporaryDirectory() as tmp:
            for arm, seed in ARMS.items():
                root = Path(tmp) / arm
                root.mkdir()
                row = attempt(placed(case, arm), root, 30, 3.0, True, seed=seed)
                panel.append(observe(case, 3.0, arm, row))
        self.assertEqual(decision(panel), "replicated_screen")
        for bad in (panel[:-1], panel[:-1] + [panel[0]]):
            with self.assertRaises(ValueError):
                decision(bad)
        for update, expected in [
            (
                {"eligibility": "review", "local": "review"},
                "placement_or_seed_sensitive",
            ),
            ({"stage": "generation_error"}, "unverified"),
            ({"cad": "fail"}, "cad_unverified"),
            ({"geometry": None}, "cad_unverified"),
            ({"mesh_sha256": None}, "unverified"),
        ]:
            self.assertEqual(decision(panel[:-1] + [{**panel[-1], **update}]), expected)
        with self.assertRaises(ValueError):
            observe(case, 3.0, "baseline", row)
