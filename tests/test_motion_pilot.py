import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.cad import product
from ops import motion_checks, motion_pilot, motion_replay


class MotionPilotTests(unittest.TestCase):
    def test_private_one_shot_consent(self):
        with patch.object(motion_pilot.mount_concepts, "_collect") as collect:
            for flag, cents in (
                (1, 52),
                (False, 52),
                (True, 52.0),
                (True, 51),
                (True, 53),
            ):
                with self.assertRaises(ValueError):
                    motion_pilot.run(Path("/tmp/unused"), consent=flag, cents=cents)
            with self.assertRaises(ValueError):
                motion_pilot.run(motion_pilot.ROOT, consent=True, cents=52)
            collect.assert_not_called()
        limits = motion_pilot.plan()["limits"]
        self.assertEqual(len(set(motion_pilot.plan()["wires"])), 2)
        self.assertEqual(limits["micro_usd"], 520000)
        calls = []
        for _ in range(2):
            calls.append(ledger.reserve(calls, limits, 2048))
        with self.assertRaises(ledger.Halt):
            ledger.reserve(calls, limits, 2048)

    def test_radial_stock_and_through_opening(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "coupon"
            program = [
                {"id": "plate", "op": "add", "shape": ["box", -15, -9, -5, 30, 18, 10]},
                {"id": "bore", "op": "cut", "shape": ["z", 0, 0, -6, 12, 3]},
                {"id": "notch", "op": "cut", "shape": ["box", 6, -1, -6, 10, 2, 12]},
            ]
            task = {
                "schema": "data-gen/task/1",
                "public": {
                    "brief": "Mounting eye test",
                    "parameters": {},
                    "bounds": [-15, -9, -5, 15, 9, 5],
                },
                "private": {
                    "regions": [
                        {
                            "id": "core",
                            "shape": ["box", -12, -3, -3, 3, 6, 6],
                            "expect": "material",
                        }
                    ]
                },
            }
            product.build(folder, program, task)
            report = motion_checks.inspect(
                (folder / "model.step").read_bytes(),
                [{"shape": ["ring_z", 0, 0, -5, 10, 3, r]} for r in (6, 7)],
            )
            self.assertTrue(motion_checks.through(report["walls"], 0, 0, 3, 10))
            self.assertFalse(motion_checks.through(report["walls"], 0, 0, 3, 9))
            self.assertEqual(report["regions"][0]["violation_mm3"], 0)
            self.assertAlmostEqual(report["regions"][1]["capacity_mm3"], 400 * math.pi)
            self.assertGreater(report["regions"][1]["violation_mm3"], 0)

    def test_invalid_answer_is_not_replaced(self):
        with patch.object(product, "run") as build:
            row = motion_replay.evaluate(
                Path("unused"), "bellcrank", None, False, replay=False
            )
            self.assertEqual(row["status"], "unverified")
            build.assert_not_called()
