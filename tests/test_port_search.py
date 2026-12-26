import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from ops import bore_benchmark, port_transfer
from ops import port_search as ports


def fixed_batch(_, images, prompts, options):
    raw = ports.lv._input(images, prompts, options)
    predictions = [
        {
            "choice": "A",
            "tokens": 185,
            "image_tokens": 100,
            "logits": [1.0] + [0.0] * (len(options) - 1),
        }
        for _ in prompts
    ]
    return {
        "input_sha256": sha256(raw).hexdigest(),
        "predictions": predictions,
        "seconds": 0.0,
    }


class PortTests(unittest.TestCase):
    def test_frozen_transfer_replay_and_no_training(self):
        with TemporaryDirectory() as tmp:
            package = Path(tmp)
            benchmark = bore_benchmark.run(package, {"status": "unavailable"}, None)
            search = ports.run(package, False)
            with patch.object(
                bore_benchmark, "train", side_effect=AssertionError("no refit")
            ):
                result = port_transfer.run(package, benchmark, search)
                for head in result["heads"].values():
                    self.assertEqual(head["central"]["false_clears"], 3)
                    self.assertEqual(head["sweep"]["localized"], 9)
                    self.assertEqual(head["sweep"]["correct"], 12)
                self.assertEqual(
                    port_transfer.run(package, benchmark, search, verify=True), result
                )
                benchmark["models"]["ridge"]["weights"][0] += 0.5
                with self.assertRaisesRegex(ValueError, "changed port transfer"):
                    port_transfer.run(package, benchmark, search, verify=True)

    def test_order_bias_is_an_abstention(self):
        rgb = np.zeros((280, 280, 3), np.uint8)
        prompts = list(map(ports.prompt, ports.ORDERS))
        batch = fixed_batch([], np.stack([rgb] * 2), prompts, ports.OPTIONS)
        batch.update(step_sha256="s", prompts=prompts)
        self.assertEqual(ports.decode(batch, rgb, "s")["decision"], "unclear")
        batch["predictions"][1].update(choice="D", logits=[0.0, 0.0, 0.0, 1.0, 0.0])
        self.assertEqual(ports.decode(batch, rgb, "s")["decision"], "left")
        with self.assertRaisesRegex(ValueError, "changed port"):
            ports.decode(batch, rgb, "other")

    def test_separate_wrong_location_missed_and_abstained(self):
        score = ports.score(
            ["clear", "left", "middle", "right", "left"],
            ["middle", "right", "unclear", "clear", "left"],
        )
        for name in (
            "wrong_port",
            "false_clears",
            "false_alarms",
            "abstentions",
            "localized",
            "correct",
        ):
            self.assertEqual(score[name], 1)
        self.assertEqual(score["localization_recall"], 0.25)
        self.assertEqual(score["defect_recall"], 0.5)

    def test_geometry_sweep_and_tampering(self):
        with TemporaryDirectory() as tmp:
            package = Path(tmp)
            folder = package / "PortSearch"
            with (
                patch.object(ports.lv, "weights", return_value=[]),
                patch.object(ports.lv, "infer", side_effect=fixed_batch) as inference,
            ):
                result = ports.run(package, True)
            self.assertEqual(inference.call_count, 18)
            self.assertEqual(result["detail"]["unique_tensors"], 6)
            self.assertEqual(result["detail"]["unique_correct"], 0)
            self.assertEqual(result["detail"]["unique_abstentions"], 6)
            self.assertEqual(result["detail"]["score"]["abstentions"], 12)
            self.assertEqual(result["robust"]["abstentions"], 12)
            self.assertEqual(result["individual"][1]["false_clears"], 9)
            geometry = result["deterministic"]
            self.assertEqual(geometry["central"]["localized"], 6)
            self.assertEqual(geometry["sweep"]["localized"], 9)
            self.assertEqual(geometry["confirmed_points"], 21)
            self.assertIn("Ministral located 0/9", ports.gallery(result))
            self.assertEqual(ports.verify(package, True), result)
            panels = [
                ports.av.pixels((folder / f"part-{i:02}.png").read_bytes())
                for i in range(8, 12)
            ]
            for changed in panels[1:]:
                np.testing.assert_array_equal(panels[0][:186], changed[:186])
                self.assertFalse(np.array_equal(panels[0][186:], changed[186:]))
            batch = ports.read(folder, "vote-00.json")
            batch["prompts"].reverse()
            ports.write(folder / "vote-00.json", batch)
            with self.assertRaisesRegex(ValueError, "changed port question"):
                ports.verify(package, True)
            (folder / "detail-00.png").write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "changed port detail"):
                ports.port_detail.evaluate(folder, ports.corpus(folder, result["rows"]))

    def test_every_window_must_resolve(self):
        fn = ports.port_detail.decision
        self.assertEqual(fn(["no", "no", "no"]), "clear")
        self.assertEqual(fn(["no", "no", "yes"]), "right")
        self.assertEqual(fn(["no", "yes", "unclear"]), "unclear")
        self.assertEqual(fn(["yes", "no", "yes"]), "unclear")
        with self.assertRaises(ValueError):
            fn(["no", "no"])

    def test_no_model_no_credit(self):
        with TemporaryDirectory() as tmp:
            package = Path(tmp)
            report = ports.run(package, False)
            self.assertEqual(report["status"], "unavailable")
            self.assertNotIn("robust", report)
            self.assertEqual(report["votes"], {})
            self.assertNotIn("Ministral located", ports.gallery(report))
            self.assertEqual(ports.verify(package, False), report)
            (package / "PortSearch/part-00.step").write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "changed port fixture"):
                ports.verify(package, False)

    def test_unknown_or_ambiguous_image_never_clears(self):
        panel = np.full((280, 280, 3), 248, np.uint8)
        locate = ports.port_witness.locate
        self.assertEqual(locate(panel)["decision"], "unclear")
        for y in (48, 140, 232):
            for x in (40, 100, 160, 220):
                panel[y - 28 : y + 28, x : x + 20] = [51, 109, 162]
        self.assertEqual(locate(panel)["decision"], "clear")
        panel[42:50, 50:105] = [51, 109, 162]
        self.assertEqual(locate(panel)["decision"], "left")
        panel[135:142, 170:227] = [51, 109, 162]
        self.assertEqual(locate(panel)["decision"], "unclear")

    def test_point_and_volume_both_required(self):
        for inside, volume in [(True, 0), (False, 0.02**3), (True, 0.01**3)]:
            self.assertFalse(
                ports.port_witness.validated(
                    {"inside": inside, "cube_overlap_mm3": volume}
                )
            )
