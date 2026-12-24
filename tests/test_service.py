import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, service
from data_gen.strict import key
from ops import cartridge_service
from ops.mechanical_vision import make


class ServiceTests(unittest.TestCase):
    def test_screen_binding_precedes_work(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "study"
            folder.mkdir(mode=0o700)
            out = Path(tmp) / "out"
            data = {
                "schema": cartridge_service.mount_screen.SCHEMA,
                "cases": {
                    f"housing-{i}": {
                        label: {"status": "geometry"}
                        for label in ("nominal", "edit", "stress")
                    }
                    for i in range(10)
                },
            }
            (folder / "screen.json").write_bytes(attachment.encode(data))
            with self.assertRaisesRegex(ValueError, "unexpected mounting"):
                cartridge_service.run(folder, out, expected="wrong")
            self.assertFalse(out.exists())
            result = cartridge_service.run(folder, out, expected=key(data))
            self.assertEqual((result["skipped"], result["both_clear"]), (30, 0))
            self.assertIsNone(result["minimum_adjusted_mm"])
            self.assertEqual(
                cartridge_service.run(folder, out, expected=key(data), replay=True),
                {**result, "replayed": True},
            )

    def test_asymmetric_offsets_and_malformed_contracts(self):
        a = [-2, -3, -1, 2, 3, 4]
        b = [-4, -8, -3, 4, 4, 6]
        plans = service.starts(a, b, "y", 2)
        self.assertEqual(plans["negative"]["start_mm"], [0, -13, 0])
        self.assertEqual(plans["positive"]["start_mm"], [0, 9, 0])
        for axis, margin in [("a", 2), ("z", 0), ("x", True)]:
            with self.assertRaises(ValueError):
                service.starts(a, b, axis, margin)
        with self.assertRaises(ValueError):
            service.starts(a, [-4, 5, -3, 4, 6, 6], "y", 2)

    def test_two_ended_sleeve_and_missing_interval(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = make(
                [("add", ["ring_z", 0, 0, -3, 6, 1, 2])], root / "moving"
            ).read_bytes()
            b = make(
                [("add", ["ring_z", 0, 0, -2, 4, 3, 8])], root / "fixed"
            ).read_bytes()
            policy = {"axis": "z", "minimum": 0.2, "separation": 1, "allowance": 0.05}
            report = service.check(a, b, **policy)
            self.assertEqual(report["status"], "clear")
            self.assertEqual(service.verify(report, a, b, **policy), key(report))
            with self.assertRaisesRegex(ValueError, "unbound"):
                service.verify(report, b, a, **policy)
            path = report["paths"]["positive"]
            self.assertGreaterEqual(path["result"]["adjusted_bound_mm"], 0.2)
            path["samples"].pop()
            with self.assertRaises(ValueError):
                service.verify(report, a, b, **policy)

    def test_clear_installed_part_cannot_pass_through_lip(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = make([("add", ["z", 0, 0, -1, 2, 2])], root / "moving").read_bytes()
            b = make(
                [
                    ("add", ["ring_z", 0, 0, -3, 6, 3, 9]),
                    ("add", ["ring_z", 0, 0, 3, 1, 1, 9]),
                ],
                root / "fixed",
            ).read_bytes()
            result = service.check(a, b, axis="z", minimum=0.1, separation=1)
            self.assertEqual(result["endpoint"]["status"], "clear")
            self.assertEqual(result["status"], "not_proven")
            self.assertEqual(result["paths"]["negative"]["result"]["status"], "clear")
            self.assertEqual(
                result["paths"]["positive"]["result"]["status"], "interference"
            )
