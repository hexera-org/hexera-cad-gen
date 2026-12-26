import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from ops import patch_review as pr


class PatchReviewTests(unittest.TestCase):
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
