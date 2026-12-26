import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from ops import patch_review as pr


class PatchReviewTests(unittest.TestCase):
    def test_plate_registration_vetoes_shift_not_interior_change(self):
        ref = np.full((280, 280, 3), 248, np.uint8)
        ref[15:265, 15:265] = 26
        ref[119:147, 119:147] = 248
        changed = ref.copy()
        changed[119:147, 119:147] = 26
        shifted = np.roll(ref, 1, axis=1)
        self.assertFalse(pr.same_outline(shifted, ref))
        self.assertTrue(pr.same_outline(changed, ref))
        maps = np.zeros((2, 2, 20, 20), "<f4")
        maps[:, :, 9, 9] = 1
        with (
            TemporaryDirectory() as tmp,
            patch.object(pr, "infer", return_value=maps.tobytes()),
        ):
            result = pr.compare(
                Path(tmp), "plate", ref, [changed, shifted], [], centers=[(133, 133)]
            )
        for method in ("pixel", "encoder"):
            positive, withheld = result[method]
            self.assertEqual(positive["neighborhood"]["station"], 0)
            self.assertIsNone(withheld["neighborhood"]["station"])
            self.assertIsNone(withheld["center_px"])
            self.assertIn("outline", withheld["abstention"])
            self.assertGreater(withheld["distance"], 0)

    def test_known_displacement_and_replay(self):
        reference = np.zeros((280, 280, 3), np.uint8)
        sample = reference.copy()
        sample[14:28, 42:56] = 255
        maps = np.zeros((1, 2, 20, 20), "<f4")
        maps[:, :, 1, 3] = 1
        with (
            TemporaryDirectory() as tmp,
            patch.object(pr, "infer", return_value=maps.tobytes()) as model,
        ):
            args = Path(tmp), "demo", reference, [sample], []
            result = pr.compare(*args)
            for method in ("pixel", "encoder"):
                self.assertEqual(result[method][0]["center_px"], [49, 21])
            self.assertEqual(result, pr.compare(*args, verify=True))
            self.assertEqual(model.call_count, 1)
            (Path(tmp) / "demo-0.png").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "heatmap"):
                pr.compare(*args, verify=True)
            with self.assertRaisesRegex(ValueError, "drift"):
                pr.compare(Path(tmp), "null", reference, [reference], [])

    def test_no_model_no_credit(self):
        image = np.zeros((280, 280, 3), np.uint8)
        result = pr.compare(None, "demo", image, [image], None)
        self.assertIsNone(result["pixel"][0]["center_px"])
        self.assertNotIn("encoder", result)

    def test_bounded_tensor(self):
        for value in (np.inf, np.nan, -1.0, 2.1):
            with self.assertRaisesRegex(ValueError, "scores"):
                pr.unpack(np.full(800, value, "<f4").tobytes(), 1)
        with self.assertRaisesRegex(ValueError, "size"):
            pr.unpack(bytes(3199), 1)

    def test_frozen_layers_and_spatial_layout(self):
        from unittest.mock import Mock

        from ops import patch_cpu

        cpu = Mock()
        cpu.norm.side_effect = lambda x, _: x
        cpu.block.side_effect = lambda x, *args: x

        def weights(name):
            if name == "vision_tower.ln_pre":
                return np.ones(1024)
            return np.eye(1024, 588, dtype=np.float32)

        images = np.zeros((3, 280, 280, 3), np.uint8)
        images[2, 14:28, 42:56] = 255
        values = patch_cpu.distances(cpu, weights, images)
        self.assertEqual(cpu.block.call_count, 16)
        self.assertEqual(values.shape, (2, 2, 20, 20))
        self.assertEqual(values[0].max(), 0)
        for level in values[1]:
            self.assertEqual(pr.peak(level)["center_px"], [49, 21])
