import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ops import cli, plate_check


class PlateCheckTests(unittest.TestCase):
    def test_no_reference_substitution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plate = root / "plate.step"
            plate.write_bytes(b"not the nominal")
            with self.assertRaisesRegex(ValueError, "unsupported nominal"):
                plate_check.run(plate, plate, root / "new")
            self.assertFalse((root / "new").exists())

    def test_gauges_do_not_clear_overcuts(self):
        clear = {
            "distance_mm": 1.0,
            "nearest_mm": [[0, 0, 0], [1, 0, 0]],
            "overlap_mm3": 0.0,
        }
        data = {
            "stations_mm": [[0, 0]] * 4,
            "source": {"gauges": [clear] * 4},
            "candidate": {"gauges": [clear] * 4},
            "delta": {"symmetric_difference_mm3": 1.0, "status": "pass"},
        }
        self.assertEqual(plate_check.verdict(data), ("changed", []))
        data["delta"]["symmetric_difference_mm3"] = 0.0
        self.assertEqual(plate_check.verdict(data), ("no_measured_material_change", []))
        data["candidate"]["gauges"][-1] = {
            "distance_mm": 0.0,
            "nearest_mm": [[0, 0, 0]] * 2,
            "overlap_mm3": 0.1,
        }
        self.assertEqual(plate_check.verdict(data), ("unverified", [3]))
        data["candidate"]["gauges"].pop()
        with self.assertRaisesRegex(ValueError, "invalid reference"):
            plate_check.verdict(data)

    def test_exit_codes(self):
        for code, status in [
            (0, "no_measured_material_change"),
            (2, "changed"),
            (3, "unverified"),
        ]:
            with (
                patch.object(
                    plate_check, "run", return_value={"status": status}
                ) as run,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    cli.main(
                        [
                            "cad-plate-check",
                            "source.step",
                            "copy.step",
                            "new",
                            "--encoder",
                        ]
                    ),
                    code,
                )
                self.assertTrue(run.call_args.kwargs["encoder"])
