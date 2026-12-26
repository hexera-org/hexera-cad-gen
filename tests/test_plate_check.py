import io
import math
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import gmsh
import numpy as np

from data_gen.cad import attachment
from data_gen.strict import loads
from ops import cli, plate_check


class PlateCheckTests(unittest.TestCase):
    def test_multiple_pixel_proposals_and_gauge_boundary(self):
        a = np.full((280, 280, 3), 248, np.uint8)
        a[20:260, 20:260] = 26
        for x in (90, 140, 190):
            a[125:155, x - 15 : x + 15] = 248
        b = a.copy()
        b[140, [90, 149, 190]] = 26
        gauges = [(-5, 0, 1), (0, 0, 1), (5, 0, 1)]
        hits = plate_check.projected_intrusions(a, b, 28, gauges)
        self.assertEqual([h["hole"] for h in hits], [1, 2, 3])
        self.assertEqual([h["interior_pixels"] for h in hits], [1, 0, 1])
        self.assertEqual([h["boundary_pixels"] for h in hits], [0, 1, 0])
        self.assertEqual(plate_check.projected_intrusions(a, a, 28, gauges), [])
        self.assertIsNone(
            plate_check.projected_intrusions(a, np.roll(b, 1, axis=0), 28, gauges)
        )

    def test_shallow_stock_loss_hidden_from_both_overviews(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, candidate = root / "a.step", root / "b.step"
            gmsh.initialize(["plate-test"], readConfigFiles=False)
            try:
                gmsh.option.setNumber("General.Terminal", 0)
                occ = gmsh.model.occ
                stock = (3, occ.addCylinder(0, 0, -6, 0, 0, 6, 26))
                for x in (-math.sqrt(162), math.sqrt(162)):
                    for y in (-math.sqrt(162), math.sqrt(162)):
                        (stock,), _ = occ.cut(
                            [stock], [(3, occ.addCylinder(x, y, -7, 0, 0, 8, 2.25))]
                        )
                occ.synchronize()
                gmsh.write(str(source))
                occ.cut([stock], [(3, occ.addBox(-0.4, 22, -0.3, 0.8, 0.8, 1))])
                occ.synchronize()
                gmsh.write(str(candidate))
            finally:
                gmsh.finalize()
            reference = source.read_bytes()
            incoming = candidate.read_bytes()
            profile = {attachment.digest(reference): [4, 18.0, 6.0]}
            with patch.dict(plate_check.PROFILES, profile):
                result = plate_check.run(source, candidate, root / "out")
                with self.assertRaises(FileExistsError):
                    plate_check.run(source, candidate, root / "out")
            self.assertEqual(result["blocked_holes"], [])
            self.assertEqual(result["status"], "changed")
            self.assertAlmostEqual(result["removed_mm3"], 0.192)
            self.assertEqual(result["missed_by"], ["middle", "sweep"])
            self.assertEqual(result["sweep_missing_signs"], ["removed"])
            self.assertEqual(result["sections_missing_signs"], [])
            detail = loads(Path(result["evidence"]).read_bytes())[
                "post_measurement_sections"
            ]
            self.assertGreater(detail["removed_pixels"], 0)
            self.assertEqual(
                detail["png_sha256"],
                attachment.digest((root / "out/detail.png").read_bytes()),
            )
            self.assertEqual(
                (source.read_bytes(), candidate.read_bytes()), (reference, incoming)
            )

    def test_no_reference_substitution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plate = root / "plate.step"
            plate.write_bytes(b"not the nominal")
            with self.assertRaisesRegex(ValueError, "unsupported nominal"):
                plate_check.run(plate, plate, root / "new")
            self.assertFalse((root / "new").exists())

    def test_partial_sweep_loss_is_not_complete_coverage(self):
        data = {
            "delta": {"added": {"volume_mm3": 0.1}, "removed": {"volume_mm3": 0.2}},
            "aligned_sections": [
                {"z_mm": -0.5, "added_pixels": 0, "removed_pixels": 2},
                {"z_mm": -3, "added_pixels": 1, "removed_pixels": 0},
            ],
        }
        signs = plate_check.signed_coverage(
            data, [np.array([248, 26]), np.array([26, 26])]
        )
        self.assertTrue(signs["removed"]["missing_from_projection"])
        self.assertFalse(signs["added"]["missing_from_projection"])
        self.assertEqual(signs["removed"]["section_hits_mm"], [-0.5])
        self.assertEqual(signs["added"]["section_hits_mm"], [-3])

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
        self.assertEqual(plate_check.evaluate(data)["status"], "changed")
        data["candidate"]["gauges"][0] = {
            "distance_mm": 0.0,
            "nearest_mm": [[0, 0, 0]] * 2,
            "overlap_mm3": 0.0,
        }
        contact = plate_check.evaluate(data)
        self.assertEqual(contact["status"], "unverified")
        self.assertTrue(contact["material_changed"])
        self.assertEqual(contact["unresolved_holes"], [1])
        self.assertEqual(contact["blocked_holes"], [])
        data["candidate"]["gauges"][0] = clear
        data["delta"]["symmetric_difference_mm3"] = 0.0
        self.assertEqual(
            plate_check.evaluate(data)["status"], "no_measured_material_change"
        )
        data["candidate"]["gauges"][-1] = {
            "distance_mm": 0.0,
            "nearest_mm": [[0, 0, 0]] * 2,
            "overlap_mm3": 0.1,
        }
        self.assertEqual(plate_check.evaluate(data)["status"], "unverified")
        self.assertEqual(plate_check.evaluate(data)["blocked_holes"], [4])
        data["candidate"]["gauges"].pop()
        with self.assertRaisesRegex(ValueError, "invalid reference"):
            plate_check.evaluate(data)

    def test_incomplete_evidence_and_projection_miss(self):
        gate = plate_check.evaluate({"unverified": "candidate topology"})
        self.assertIsNone(gate["blocked_holes"])
        self.assertIsNone(gate["material_changed"])
        self.assertEqual(gate["status"], "unverified")
        data = {
            "middle": {"pixel": [{"distance": 0.0}]},
            "sweep": {"pixel": [{"distance": 0.1}]},
        }
        coverage = plate_check.coverage(data, True)
        self.assertTrue(coverage["middle"]["missed_material_change"])
        self.assertFalse(coverage["sweep"]["missed_material_change"])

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
