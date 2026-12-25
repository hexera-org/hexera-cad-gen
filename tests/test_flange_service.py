import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.cad import coupling, fastener, flange_joint, plate_sheet, product
from data_gen.strict import key, loads
from ops import flange_access as access
from ops import flange_job
from ops import flange_pilot as pilot

from .test_coupling import FIXTURE

EDIT = {"holes": 4, "phase": 45, "thick": 4, "plate": 9.5, "flange": 48}


class FlangeServiceTests(unittest.TestCase):
    def test_installed_job_and_modified_joint(self):
        spec = {
            "shaft_mm": 12,
            "torque_nm": 2.4,
            "axial_n": 200,
            "bolt_circle_mm": 36,
            "dimensions": FIXTURE,
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mounted"
            result = flange_job.run(root, spec, EDIT)
            self.assertEqual(result["status"], "screen_pass", result)
            self.assertEqual(result["release"], "HOLD")
            self.assertFalse(result["stack"]["threads_modeled"])
            for label in ("nominal", "short"):
                folder = root / (label + "-installed")
                joint = loads((folder / "joint.json").read_bytes())
                self.assertEqual(
                    key(joint), result["cases"][label]["joint"]["joint_id"]
                )
                self.assertEqual(len(joint["members"]), 21)
                self.assertEqual(
                    len(
                        ET.parse(folder / "plate.svg").findall(
                            ".//{http://www.w3.org/2000/svg}circle"
                        )
                    ),
                    7,
                )
                self.assertIn("M4 washer,8,", (folder / "parts.csv").read_text())
                self.assertAlmostEqual(plate_sheet.dimensions(joint)["pcd"], 36)
                joint["assembly"]["walls"]["plate"].pop()
                with self.assertRaisesRegex(ValueError, "plate pattern"):
                    plate_sheet.render(joint)
                self.assertEqual(len(joint["assembly"]["pairs"]), 210)
                self.assertEqual(
                    sum("seat" in v for v in joint["assembly"]["pairs"]), 17
                )
                self.assertFalse(joint["access"]["blocked"])
                self.assertEqual(len(joint["access"]["measurements"]["stations"]), 4)
                for row in joint["stations"]:
                    self.assertAlmostEqual(row["projection_mm"], 1.7)
                    self.assertAlmostEqual(row["clearances_mm"]["hub"], 0.25)
                    self.assertAlmostEqual(row["clearances_mm"]["plate"], 0.25)
            with self.assertRaises(ValueError):
                flange_job.run(root, spec, EDIT)
            (root / "short-installed" / "assembly.step").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed installed"):
                flange_job.run(root, spec, EDIT, replay=True)

    def test_clocking_and_projection(self):
        for phase in (45, 120, 359):
            edit = {**EDIT, "phase": phase}
            dims = flange_joint.revise(FIXTURE, edit, 12, 36)
            pattern, stack, masters = flange_joint.hardware(dims, edit, 12, 36)
            body = coupling.recipe(dims, 12, 36)
            flange_joint.rotate_pattern(body, "hub", phase)
            station = fastener.plan(pattern, stack)["selected"]
            self.assertAlmostEqual(station["projection_mm"][0], 1.32)
            self.assertAlmostEqual(station["projection_mm"][1], 2.08)
            for recipe, name in [(body, "hub"), (masters, "plate")]:
                cuts = product.expand(recipe)[name][0][-4:]
                for step, (x, y) in zip(cuts, pattern.centers(), strict=True):
                    self.assertAlmostEqual(step["shape"][1], x)
                    self.assertAlmostEqual(step["shape"][2], y)

    def test_no_implicit_repairs(self):
        for changes in (
            {"phase": 90},
            {"phase": 360},
            {"phase": True},
            {"plate": 6.1},
            {"pin": 6},
            {"holes": 3.0},
            {"flange": 46},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                flange_joint.revise(FIXTURE, {**EDIT, **changes}, 12, 36)
        for depth in (8, 10):
            edit = {**EDIT, "plate": depth, "thick": 5}
            dims = flange_joint.revise(FIXTURE, edit, 12, 36)
            with self.assertRaisesRegex(ValueError, "bolt length"):
                flange_joint.hardware(dims, edit, 12, 36)

    def test_authorization_and_no_retry(self):
        calls = []
        for _ in range(4):
            calls.append(ledger.reserve(calls, pilot.LIMITS, 2048))
        self.assertEqual(ledger.totals(calls)["micro_usd"] * 4, 4096000)
        with self.assertRaises(ledger.Halt):
            ledger.reserve(calls, pilot.LIMITS, 1)
        bodies = [{"i": i} for i in range(16)]
        frozen = {"wires": list(map(key, bodies))}
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot, "prepare", return_value=(bodies, frozen)),
            patch.object(
                pilot.astra_pilot, "metered", side_effect=ledger.Halt("stop")
            ) as send,
        ):
            d = Path(tmp)
            args = (d / "campaign", d / "margin", d / "access", d / "out")
            for flag, cents, expected in [
                (False, 410, key(frozen)),
                (1, 410, key(frozen)),
                (True, 410.0, key(frozen)),
                (True, 411, key(frozen)),
                (True, 410, "other"),
            ]:
                with self.assertRaises(ValueError):
                    pilot.run(*args, consent=flag, cents=cents, expected=expected)
            send.assert_not_called()
            for error in (ledger.Halt, FileExistsError):
                with self.assertRaises(error):
                    pilot.run(*args, consent=True, cents=410, expected=key(frozen))
            send.assert_called_once()

    def test_access_must_cover_neighbors(self):
        request = {
            "centers": [[18, 0]],
            "signatures": dict.fromkeys(("pin", "bolt_0", "nut_0", "bolt_1")),
        }
        clear = {
            "distance_mm": 1,
            "nearest_mm": [[0, 0, 0], [0, 0, 1]],
            "overlap_mm3": 0,
        }
        station = {k: {"pin": clear, "bolt_1": clear} for k in ("upper", "lower")}
        evidence = {"request_id": key(request), "stations": [station]}
        self.assertEqual(access.verify(request, evidence), [])
        station["upper"]["pin"] = {
            "distance_mm": 0,
            "nearest_mm": [[0, 0, 0]] * 2,
            "overlap_mm3": 0.5,
        }
        self.assertEqual(access.verify(request, evidence)[0]["part"], "pin")
        del station["lower"]["bolt_1"]
        with self.assertRaises(ValueError):
            access.verify(request, evidence)
