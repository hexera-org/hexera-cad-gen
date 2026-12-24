import json
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen.cad import astra, critic, slices
from data_gen.strict import key, loads
from ops import local_vision as local
from ops import mechanical_vision
from ops import ministral_cpu as cpu


class LocalVisionTests(unittest.TestCase):
    def test_bfloat_stream_only_selected_rows(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            header = json.dumps(
                {
                    "test.weight": {
                        "dtype": "BF16",
                        "shape": [2, 2],
                        "data_offsets": [0, 8],
                    }
                }
            ).encode()
            (folder / "test.safetensors").write_bytes(
                len(header).to_bytes(8, "little")
                + header
                + np.array([0, 0x3F80, 0xBF80, 0x4000], dtype="<u2").tobytes()
            )
            w = cpu.Weights(folder)
            np.testing.assert_array_equal(w("test"), [[0, 1], [-1, 2]])
            np.testing.assert_array_equal(
                w("test", [1, 0, 1]), [[-1, 2], [0, 1], [-1, 2]]
            )
            with (
                self.assertRaisesRegex(ValueError, "unexpected checkpoint"),
                patch.dict(local.FILES, {"test.safetensors": "0" * 64}, clear=True),
            ):
                local.weights(folder)

    def test_attention_is_causal_and_batches_independent(self):
        rng = np.random.default_rng(42)
        width = 256

        def weight(name):
            if "norm" in name:
                return np.ones(width, np.float32)
            out = 128 if name.endswith(("k_proj", "v_proj")) else width
            return np.eye(out, width, dtype=np.float32)

        x = rng.standard_normal((2, 4, width), dtype=np.float32)
        mask = np.triu(np.full((4, 4), -np.inf, dtype=np.float32), 1)
        rope = cpu.angles(4, None)
        out = cpu.block(x.copy(), weight, "", rope, mask)
        x[0, 3] *= -1
        x[1] += 12
        changed = cpu.block(x.copy(), weight, "", rope, mask)
        np.testing.assert_allclose(out[0, :3], changed[0, :3], rtol=1e-5, atol=1e-5)
        self.assertFalse(np.allclose(out[0, 3], changed[0, 3]))
        self.assertFalse(np.allclose(out[1], changed[1]))

    def test_axial_positions_and_rotation(self):
        cos, sin = cpu.angles(6, (2, 3))
        self.assertEqual(cos.shape, (6, 32))
        self.assertTrue((sin[1, :16] == 0).all())
        self.assertTrue((sin[3, 16:] == 0).all())
        x = np.arange(384, dtype=np.float32).reshape(6, 64)
        rotated = cpu.rotate(x, cos, sin)
        np.testing.assert_allclose(cpu.rotate(rotated, cos, -sin), x, rtol=1e-5)

    def test_public_sheet_and_input_binding(self):
        image = np.zeros((321, 963, 3), dtype=np.uint8)
        image[:, :321, 0] = 255
        image[:, 642:, 2] = 255
        columns = ["front", "top", "right"]
        public = {"brief": "Example", "columns": columns}
        view = {
            "views": {column: {} for column in columns},
            "panel_order": columns,
            "side": 321,
            "png_hex": slices.png(image).hex(),
        }
        packet = astra.body(
            {
                "brief": "Example",
                "parameters": {},
                "spec": {"bounds": [0, 0, 0, 1, 1, 1], "values": {}},
                "instructions": critic.INSTRUCTIONS,
                "images": [view],
                "can_request_view": False,
            }
        )
        rgb = local.unpack(packet, public)
        self.assertEqual(rgb.shape, (168, 504, 3))
        self.assertEqual(rgb[80, 80].tolist(), [255, 0, 0])
        self.assertEqual(rgb[80, -80].tolist(), [0, 0, 255])
        packet["input"][0]["content"][1]["image_url"] = "https://invalid.example/"
        with self.assertRaises(ValueError):
            local.unpack(packet, public)

    def test_inference_stays_separate_from_private_scoring(self):
        def fake(files, images, questions, options):
            rows = []
            for i in range(len(questions)):
                rows.append(
                    {
                        "tokens": 64,
                        "image_tokens": 16,
                        "choice": options[i],
                        "logits": [float(j == i) for j in range(len(options))],
                    }
                )
            return {
                "input_sha256": sha256(
                    local._input(images, questions, options)
                ).hexdigest(),
                "predictions": rows,
                "seconds": 1,
            }

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            output = folder / "out"
            manifest = {"public": {"gear": {}}}
            images = np.zeros((3, 112, 112, 3), dtype=np.uint8)
            with (
                patch.object(
                    local,
                    "prepare",
                    return_value=(manifest, [("gear", images, "question")]),
                ),
                patch.object(local, "weights", return_value=[]),
                patch.object(local, "infer", side_effect=fake),
                patch.object(
                    mechanical_vision, "evaluate", return_value={"cases": 3}
                ) as scorer,
            ):
                local.run(folder, folder, output)
                scorer.assert_not_called()
                self.assertEqual(local.score(folder, output), {"cases": 3})
                images[0, 0, 0] = 120
                with self.assertRaisesRegex(ValueError, "changed model input"):
                    local.score(folder, output)
                images[0, 0, 0] = 0
                record = loads((output / "inference.json").read_bytes())
                answers = loads((output / "answers.json").read_bytes())
                self.assertEqual(record["answers_id"], key(answers))
                record["batches"]["gear"]["predictions"][0]["choice"] = "E"
                (output / "inference.json").write_text(json.dumps(record))
                with self.assertRaisesRegex(ValueError, "invalid logits"):
                    local.score(folder, output)
                self.assertEqual(scorer.call_count, 1)

    def test_bore_projection_and_no_whole_part_approval(self):
        image = np.zeros((321, 642, 3), dtype=np.uint8)
        image[122:178, 321 + 142 : 321 + 198] = 255
        request = {
            "images": [
                {
                    "camera": {"preset": "full"},
                    "side": 321,
                    "status": "sampled",
                    "panel_order": ["front", "top"],
                    "views": {
                        "front": {},
                        "top": {"basis": [[1, 0, 0], [0, -1, 0], [0, 0, 1]]},
                    },
                    "png_hex": slices.png(image).hex(),
                    "focus_mm": [0, 0, 0],
                    "width_mm": 321,
                }
            ]
        }
        images, px = local.crops(request, [(10, 10), (-50, -50)])
        self.assertEqual(px, [[170, 150], [110, 210]])
        self.assertTrue((images[0] == 255).all())
        self.assertFalse(images[1].any())
        yes, no = {"choice": "A"}, {"choice": "B"}
        self.assertEqual(local.bore_decision([yes, no], px)["pixel"], px[1])
        for predictions in ([yes, yes], [no, no]):
            self.assertEqual(
                local.bore_decision(predictions, px), {"verdict": "unverified"}
            )
        for sites in ([], [(1, 2), (1, 2)], [(999, 0)]):
            with self.assertRaises(ValueError):
                local.crops(request, sites)
