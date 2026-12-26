import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen.cad import attachment
from data_gen.cad import plate_trials_worker as kernel
from ops import plate_pilot as pilot


class PlatePilotTests(unittest.TestCase):
    def test_station_frame_and_abstention(self):
        points = kernel.stations((4, 18.0, 6.0))
        self.assertEqual(pilot.proposal([203, 77], points, 56), 0)
        self.assertEqual(pilot.proposal([77, 203], points, 56), 2)
        self.assertIsNone(pilot.proposal(None, points, 56))
        self.assertIsNone(pilot.proposal([140, 140], points, 56))
        with self.assertRaisesRegex(ValueError, "unsupported"):
            kernel.stations((4, 19.0, 6.0))

    def test_recovery_requires_gauges_and_both_differences(self):
        clear = {
            "distance_mm": 1.0,
            "nearest_mm": [[0, 0, 0], [1, 0, 0]],
            "overlap_mm3": 0.0,
        }
        delta = {
            "status": "pass",
            "added": {"volume_mm3": 0.0},
            "removed": {"volume_mm3": 0.0},
            "symmetric_difference_mm3": 0.0,
        }
        row = {"gauges": [clear] * 4, "delta": delta}
        self.assertEqual(pilot.assess_cut(row), "nominal geometry recovered")
        for sign in ("added", "removed"):
            row["delta"] = {**delta, sign: {"volume_mm3": 0.001}}
            self.assertIn("rejected", pilot.assess_cut(row))
        row["delta"] = delta
        row["gauges"][2] = {
            **clear,
            "overlap_mm3": 0.01,
            "distance_mm": 0.0,
            "nearest_mm": [[0, 0, 0], [0, 0, 0]],
        }
        self.assertIn("obstruction", pilot.assess_cut(row))
        row["gauges"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            pilot.assess_cut(row)

    def test_masked_prior_and_stale_artifacts(self):
        heat = np.zeros((20, 20))
        heat[0, 0] = 1.0
        centers = [(70, 70), (210, 210)]
        self.assertIsNone(pilot.patches.neighborhoods(heat, centers)["station"])
        heat[15, 15] = 0.5
        self.assertEqual(pilot.patches.neighborhoods(heat, centers)["station"], 1)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.step"
            pilot.save_or_check(path, b"fixture", False)
            with self.assertRaisesRegex(ValueError, "changed pilot"):
                pilot.save_or_check(path, b"other", True)

    def test_wrong_source_never_reaches_kernel(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot.thread, "_worker") as worker,
        ):
            root = Path(tmp)
            pilot.write(root / "inputs.json", {})
            (root / "Compact").mkdir()
            (root / "Compact/plate.step").write_bytes(b"wrong")
            visual = {
                "status": "unavailable",
                "worker": attachment.digest(pilot.av.lv.WORKER.read_bytes()),
                "cases": {"00": {"members": {"plate": {"sha256": "other"}}}},
            }
            with self.assertRaisesRegex(ValueError, "changed plate"):
                pilot.run(root, visual)
            worker.assert_not_called()
