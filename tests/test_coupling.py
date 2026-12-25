import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.cad import coupling, coupling_check, pin_escape, product
from data_gen.strict import key, loads
from ops import coupling_job, keeper_margin
from ops import coupling_pilot as pilot

FIXTURE = dict(
    zip(coupling.FIELDS, [23, 30, 48, 5, 4, 6, 9, 10, 3, 1, 4, 0.05, 0.05], strict=True)
)


class CouplingTests(unittest.TestCase):
    def test_keeper_play_blocks_false_pass(self):
        self.assertGreater(keeper_margin.onset(25, 8.08) + 0.1, 1.25)
        self.assertLess(keeper_margin.onset(25, 8.08), 1.25)
        self.assertGreater(keeper_margin.onset(27, 9.08), 1.25)
        with self.assertRaises(ValueError):
            keeper_margin.onset(20, 20)
        case = {"audit": {}, "failures": [], "status": "pass"}
        with patch.object(
            keeper_margin, "challenge", return_value={"meets_shift_control": False}
        ):
            row = coupling_job.require_keeper(None, case, FIXTURE, pilot.LOADS[0], 0)
        self.assertEqual(row["status"], "reject")
        self.assertEqual(row["failures"], ["keeper_play"])
        self.assertEqual(case["failures"], [])

    def test_detect_unretained_pin_and_obstruction(self):
        def component(name, shape, bounds):
            return {
                "name": name,
                "program": [{"op": "add", "id": "blank", "shape": shape}],
                "bounds": bounds,
                "regions": [{"id": "stock", "expect": "material", "shape": shape}],
            }

        pin = component("pin", ["z", 0, 0, -1, 10, 2], [-2, -2, -1, 2, 2, 9])
        hub = component("hub", ["ring_z", 0, 0, 0, 8, 2.2, 5], [-5, -5, 0, 5, 5, 8])
        cap = component("stop", ["box", -4, -4, 12, 8, 8, 2], [-4, -4, 12, 4, 4, 14])
        with TemporaryDirectory() as tmp:
            for members, expected in [
                ([pin, hub], "free_axial_escape"),
                ([pin, hub, cap], "inconclusive"),
            ]:
                folder = Path(tmp) / expected
                product.run(folder, {"dimensions": {}, "parts": members})
                row = pin_escape.inspect(folder / "assembly.step")
                self.assertEqual(row["status"], expected)
                self.assertEqual(row["candidates"], 1)
                self.assertFalse(row["manufacturing_qualified"])

    def test_installed_retention_and_mutations(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "coupling"
            recipe = coupling.recipe(FIXTURE, 12, 36)
            result = product.run(folder, recipe)
            controls = pilot.plan()["controls"]
            row = coupling_check.audit(
                folder, result["product_id"], FIXTURE, pilot.LOADS[0], 0, controls
            )
            self.assertEqual(row["failures"], [])
            self.assertFalse(row["manufacturing_qualified"])
            self.assertAlmostEqual(row["interfaces"]["wire_radial_mm"], 0.1)
            report = loads((folder / "product.json").read_bytes())
            request = {
                "controls": controls,
                "dims": {**FIXTURE, "shaft": 12, "pcd": 36},
                "volumes": {k: v["volume_mm3"] for k, v in report["members"].items()},
                "sha256": report["assembly"]["assembly_sha256"],
            }
            raw = row["audit"]
            for direction, mode, value in [
                ("-1", "keeper", 0),
                ("1", "head", 0),
                ("-1", "shaft_twist", 0),
                ("1", "unlocked_pull", 1),
            ]:
                with patch.dict(raw["controls_mm3"][direction], {mode: value}):
                    self.assertEqual(
                        coupling_check.verify(raw, request)[1], [mode + ":" + direction]
                    )
            with (
                patch.dict(raw["corridors"]["pin"]["shaft"], {"overlap_mm3": 0.01}),
                self.assertRaisesRegex(ValueError, "blocked"),
            ):
                coupling_check.verify(raw, request)
            raw["cylinders"]["hub"].pop()
            with self.assertRaises(ValueError):
                coupling_check.verify(raw, request)
            (folder / "assembly.step").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed assembly"):
                coupling_check.audit(
                    folder, result["product_id"], FIXTURE, pilot.LOADS[0], 0, controls
                )

    def test_budget(self):
        frozen = pilot.plan()
        self.assertEqual(len(set(frozen["wires"])), 16)
        limits = frozen["limits"]
        self.assertLessEqual(limits["micro_usd"], pilot.astra_pilot.LIMITS["micro_usd"])
        calls = []
        for _ in range(4):
            calls.append(ledger.reserve(calls, limits, 2048))
        self.assertEqual(4 * ledger.totals(calls)["micro_usd"], 4096000)
        with self.assertRaises(ledger.Halt):
            ledger.reserve(calls, limits, 1)
        with (
            TemporaryDirectory() as tmp,
            patch.object(
                pilot.astra_pilot, "metered", side_effect=ledger.Halt("stop")
            ) as send,
        ):
            root = Path(tmp) / "coupling"
            for flag, cents, expected in [
                (False, 410, key(frozen)),
                (True, 410.0, key(frozen)),
                (True, 411, key(frozen)),
                (True, 410, "wrong"),
            ]:
                with self.assertRaises(ValueError):
                    pilot.run(root, consent=flag, cents=cents, expected=expected)
            send.assert_not_called()
            for error in (ledger.Halt, FileExistsError):
                with self.assertRaises(error):
                    pilot.run(root, consent=True, cents=410, expected=key(frozen))
            send.assert_called_once()

    def test_dimension_contract(self):
        for patch_ in (
            {"pin": True},
            {"hub": 23.5},
            {"wire": 0.5},
            {"holes": 4.0},
            {"drill": 0.07},
            {"extra": 1},
            {"radial": math.nan},
        ):
            with self.subTest(patch_=patch_), self.assertRaises(ValueError):
                coupling.recipe({**FIXTURE, **patch_}, 12, 36)
        recipe = coupling.recipe(FIXTURE, 12, 36)
        for change in (0, -2):
            parts = product.expand(recipe, {"height": 30 + change})
            self.assertEqual(set(parts), {"shaft", "hub", "pin", "keeper"})
            self.assertEqual(parts["shaft"][0][-1]["shape"][3], 21 + change)
            self.assertEqual(parts["pin"][0][0]["shape"][3], 21 + change)
            self.assertEqual(len(parts["hub"][0]), 8)

    def test_simultaneous_loading(self):
        load = pilot.LOADS[0]
        row = coupling.screen(FIXTURE, load)
        self.assertFalse(row["failures"])
        self.assertAlmostEqual(row["factored_per_side_n"], 1.5 * math.hypot(250, 100))
        self.assertAlmostEqual(row["pin_combined_mpa"], 115.08316261828)
        for name, change in [
            ("pin", {"pin": 4}),
            ("wall", {"hub": 20}),
            ("end", {"end": 6}),
            ("access", {"end": 16, "height": 24}),
        ]:
            self.assertIn(
                name, coupling.screen({**FIXTURE, **change}, load, -2)["failures"]
            )
