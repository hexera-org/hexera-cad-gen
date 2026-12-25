import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import thread
from data_gen.strict import loads


class ThreadTests(unittest.TestCase):
    def test_limits_and_loss_of_clearance(self):
        p = thread.Pair()
        for changes in (
            {"hand": True},
            {"hand": 0},
            {"turns": 8.0},
            {"turns": 6},
            {"flats": 6},
            {"nut": 1},
            {"depth": 0},
            {"pitch": float("nan")},
            {"projection": 0},
            {"relief": 0.4},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(p, **changes)
        with self.assertRaises(ValueError):
            p.pose(9)
        with self.assertRaises(ValueError):
            p.clearance(lead_error=0.07)
        with self.assertRaises(ValueError):
            p.clearance(radial_error=0.05)
        self.assertGreater(
            p.clearance(radial_error=0.015, lead_error=0.01)["distance_lower_mm"], 0.025
        )

    def test_screw_phase(self):
        for hand in (-1, 1):
            p = thread.Pair(hand=hand)
            for i in range(101):
                pose = p.pose(7.8 * i / 100)
                for j in range(41):
                    start = j / 41
                    phase = (
                        start + pose["angle_deg"] / 360 - hand * pose["dz_mm"] / p.pitch
                    )
                    self.assertAlmostEqual(p.radius(start), p.radius(phase))
            for pose in p.controls().values():
                phase = pose["angle_deg"] / 360 - hand * pose["dz_mm"] / p.pitch
                self.assertLess(p.radius(phase) + p.relief, p.radius(0))

    def test_real_pair_and_evidence(self):
        p = thread.Pair()
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "right"
            result = thread.run(out, p)
            self.assertEqual(result["surface_samples"], 130208)
            self.assertGreater(result["distance_lower_mm"], 0.05)
            self.assertEqual(
                thread.run(out, p, replay=True), {**result, "replayed": True}
            )
            parts = loads((out / "result.json").read_bytes())["members"]
            scans = loads((out / "scan.json").read_bytes())["scans"]
            self.assertTrue(math.isclose(scans["nut"]["nut"][0]["signed_lead_mm"], 1))
            for hand in (-1,):
                with self.assertRaisesRegex(ValueError, "screw surface"):
                    thread.validate(replace(p, hand=hand), parts, scans)
            scans["controls"]["straight"]["inside"][0] = 0
            with self.assertRaisesRegex(ValueError, "interference"):
                thread.validate(p, parts, scans)
            (out / "partial.step").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed thread evidence"):
                thread.run(out, p, replay=True)
