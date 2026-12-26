import unittest
from unittest.mock import patch

import numpy as np

from data_gen.cad import assembly_scene_worker as scene
from ops import ministral_cpu as cpu
from ops import perception
from ops import vision_reference as ref


class PerceptionTests(unittest.TestCase):
    def test_external_calibration_cannot_be_applied_to_another_image(self):
        self.assertIn(
            "unverified", perception.calibration({"input_sha256": "other"})["status"]
        )
        record = {
            "tokens": 163,
            "choice": "A",
            "image_tokens": 100,
            "logits": list(perception.ORACLE_LOGITS),
        }
        batch = {"input_sha256": perception.ORACLE_INPUT, "predictions": [record]}
        self.assertEqual(perception.calibration(batch)["status"], "matched")
        record["logits"][0] += 0.01
        with self.assertRaisesRegex(ValueError, "external reference"):
            perception.calibration(batch)

    def test_budget_split_records_both_inputs(self):
        import json
        import subprocess

        row = {
            "choice": "A",
            "tokens": 170,
            "image_tokens": 100,
            "logits": [1.0, 0.0, 0.0],
        }
        ok = subprocess.CompletedProcess([], 0, json.dumps([row, row]).encode())
        oom = subprocess.CompletedProcess([], 137)
        images = np.zeros((4, 280, 280, 3), np.uint8)
        questions = ["q1", "q2", "q3", "q4"]
        with patch.object(perception.lv.subprocess, "run", side_effect=[oom, ok, ok]):
            batch = perception.lv.infer([], images, questions, "ABC")
        self.assertEqual(len(batch["predictions"]), 4)
        batch["sub_batches"].reverse()
        with self.assertRaisesRegex(ValueError, "changed model input"):
            perception.lv.validate_batch(batch, images, questions, "ABC")

    def test_reference_rotary_and_causality(self):
        rng = np.random.default_rng(101)
        for grid, width in ((None, 128), ((2, 3), 64)):
            q = rng.normal(size=(6, 4, width)).astype(np.float32)
            r = ref.rotary(q, grid)
            np.testing.assert_allclose(
                r,
                cpu.rotate(q.transpose(1, 0, 2), *cpu.angles(6, grid)).transpose(
                    1, 0, 2
                ),
                atol=2e-6,
            )
            v = q[:, :2]
            out = ref.attention(r, r[:, :2], v, True)
            np.testing.assert_allclose(out[0], np.repeat(v[0], 2, axis=0).ravel())

    def test_projection_overlap_and_crop(self):
        a = np.zeros((192, 192), bool)
        b = a.copy()
        a[90:100] = True
        b[:, 90:100] = True
        x = scene.composite({"shaft": a, "pin": b})
        np.testing.assert_array_equal(x, scene.composite({"pin": b, "shaft": a}))
        np.testing.assert_array_equal(x[96, 96], scene.OVERLAP)
        with self.assertRaisesRegex(ValueError, "crop"):
            perception.crop(np.zeros((280, 280, 3)), (5, 5, 100))

    def test_both_orders_required(self):
        replies = [
            {"predictions": [{"choice": a} for a in seq]} for seq in ("ABAB", "BAAB")
        ]
        with patch.object(perception.lv, "infer", side_effect=replies):
            result = perception.paired(
                [], np.zeros((4, 280, 280, 3)), ["q", "r"], "ABAB"
            )
        self.assertEqual(result["passed_pairs"], 1)
