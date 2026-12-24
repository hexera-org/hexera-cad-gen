import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import assembly, fit, journal
from data_gen.strict import loads
from ops import journal_pilot, mechanical_vision

from .test_assembly import build, pin
from .test_session import HOLE, STOCK, TASK

RULE = {
    "shaft": "pin",
    "bearing": "plate",
    "axis": "z",
    "station_mm": [15, 10, 3],
    "radial_gap_mm": [0.25, 0.55],
    "minimum_engagement_mm": 5.8,
    "datum_tolerance_mm": 0.2,
    "shaft_radius_error_mm": 0.04,
    "bore_radius_error_mm": 0.03,
    "relative_offset_mm": 0.06,
    "axial_float_mm": 1.2,
}


def wall(radius, start, end, inward=False, x=15):
    return {
        "axis": "z",
        "inward": inward,
        "radius_mm": radius,
        "rims_mm": [[x, 10, start], [x, 10, end]],
        "area_mm2": math.tau * radius * (end - start),
    }


class JournalTests(unittest.TestCase):
    def test_pilot_grid_keeps_hidden_settings_local(self):
        for case in journal_pilot.CASES:
            brief = journal_pilot.brief(case)
            wire = journal_pilot.request(case)
            self.assertEqual(loads(wire["input"].split(": ", 1)[1]), brief["public"])
            self.assertEqual(
                len(
                    journal_pilot.grid_pilot.grid(
                        journal_pilot.grid_pilot.expanded(brief)
                    )
                ),
                9,
            )
            journal.contract(
                ("rear", "front", "spindle"), journal_pilot.interfaces(case)
            )
        with (
            TemporaryDirectory() as tmp,
            patch.object(journal_pilot.astra_pilot, "metered") as send,
        ):
            root = Path(tmp) / "pilot"
            for consent, cents in ((1, 47), (True, 46), (False, 47), (True, 47.0)):
                with self.assertRaises(ValueError):
                    journal_pilot.run(root, consent=consent, cents=cents)
            self.assertFalse(root.exists())
            send.assert_not_called()

    def test_worker_must_bind_both_inputs(self):
        def worker(root, module):
            (root / "walls.json").write_text(
                '{"step_sha256":["wrong","wrong"],"walls":[[],[]]}'
            )
            return []

        with (
            patch.object(journal, "kernel", worker),
            patch.object(journal.subprocess, "run"),
            self.assertRaisesRegex(ValueError, "unbound"),
        ):
            journal.check(b"one", b"two", ["pin", "plate"], RULE)

    def test_strict_inputs_before_opening_sessions(self):
        parts = [("pin", Path("pin")), ("plate", Path("plate"))]
        with patch.object(assembly.corpus, "_verify") as verify:
            for change in (
                {"shaft": "plate"},
                {"shaft": "other"},
                {"station_mm": [0, 0]},
                {"minimum_engagement_mm": 0},
                {"axis": "xy"},
                {"datum_tolerance_mm": True},
                {"relative_offset_mm": -1},
                {"radial_gap_mm": [0, 1]},
                {"bore_radius_error_mm": float("nan")},
                {"extra": 0},
            ):
                with self.assertRaises(ValueError):
                    assembly.run(Path("out"), parts, 0, journals=[{**RULE, **change}])
            for items in (
                [],
                {},
                [RULE, RULE],
                [RULE, {**RULE, "shaft": "plate", "bearing": "pin"}],
            ):
                with self.assertRaises(ValueError):
                    journal.contract(dict(parts), items)
            verify.assert_not_called()

    def test_radius_stack_covers_either_side_and_both_axial_extremes(self):
        bore = [wall(3, 0, 6, True)]
        nominal = journal.assess(RULE, [wall(2.6, -1, 7)], bore)
        self.assertEqual(nominal["status"], "pass")
        self.assertAlmostEqual(nominal["minimum_overlap_mm"], 5.8)
        for shaft in (wall(2.6, -1, 6.8), wall(2.6, -0.8, 7)):
            self.assertEqual(journal.assess(RULE, [shaft], bore)["failures"], ["short"])
        self.assertEqual(
            journal.assess(RULE, [wall(2.6, -1, 7, x=15.03)], bore)["failures"],
            ["tight", "loose"],
        )
        for radius, expected in ((2.7, "tight"), (2.5, "loose")):
            self.assertEqual(
                journal.assess(RULE, [wall(radius, -1, 7)], bore)["failures"],
                [expected],
            )

    def test_ambiguous_wrong_orientation_or_missing_is_unverified(self):
        shaft = wall(2.6, -1, 7)
        bore = wall(3, 0, 6, True)
        for choices in (
            [],
            [shaft, shaft],
            [bore],
            [wall(2.6, 3, 7)],
            [wall(2.6, -1, 7, x=16)],
        ):
            self.assertEqual(
                journal.assess(RULE, choices, [bore])["status"], "unverified"
            )
        for bad in (
            {"area_mm2": 0},
            {"inward": 0},
            {"rims_mm": [[15, 10, -1], [15.1, 10, 7]]},
        ):
            with self.assertRaises(ValueError):
                journal.assess(RULE, [{**shaft, **bad}], [bore])

    def test_partial_wall_and_unrelated_surface_do_not_count(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def solid(name, *steps):
                return mechanical_vision.make(steps, root / name).read_bytes()

            shaft = solid("shaft", ("add", ["z", 15, 10, -1, 8, 2.6]))
            stock = ("add", ["z", 15, 10, 0, 6, 7])
            hole = ("cut", ["z", 15, 10, -1, 8, 3])
            for name, steps in (
                ("split", [stock, hole, ("cut", ["box", 15, 9, -1, 9, 2, 8])]),
                ("short", [("add", ["z", 15, 10, 1, 4, 7]), hole]),
                ("loose", [stock, ("cut", ["z", 15, 10, -1, 8, 3.2])]),
            ):
                sleeve = solid(name, *steps)
                self.assertEqual(fit.check_bytes(shaft, sleeve, 0.1)["status"], "clear")
                report = journal.check(shaft, sleeve, ["pin", "plate"], RULE)
                if name == "split":
                    self.assertEqual(report["status"], "unverified")
                else:
                    self.assertEqual(report["failures"], [name])

    def test_loose_but_clear_assembly_repaired_and_replayed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shaft = pin(root / "pin", "=radius-0.4")
            task = {
                **TASK,
                "private": {
                    "regions": [
                        TASK["private"]["regions"][0],
                        {
                            "id": "rim",
                            "expect": "material",
                            "shape": ["ring_z", 15, 10, 0, 6, "=radius+0.2", 6],
                        },
                    ]
                },
            }
            loose = build(
                root / "loose",
                task,
                [STOCK, {**HOLE, "shape": ["z", 15, 10, -1, 8, "=radius+0.15"]}],
            )
            revised = build(root / "fixed", task, [STOCK, HOLE])
            parts = [("plate", loose), ("pin", shaft)]
            options = {
                "journals": [RULE],
                "replace": ("plate", revised),
                "scope": {"windows": [["z", 15, 10, -1, 8, 3.2]], "mode": "add"},
                "insertion": ("pin", [0, 0, -9]),
            }
            out = root / "audit"
            result = assembly.run(out, parts, 0.1, **options)
            self.assertEqual(result["status"], "clear")
            self.assertEqual(result["journals_checked"], 2)
            audit = loads((out / "audit.json").read_bytes())
            for row in audit["original"]:
                self.assertEqual(row["static_status"], "clear")
                self.assertEqual(row["path"]["status"], "clear")
                self.assertEqual(row["journal"]["failures"], ["loose"])
                self.assertEqual(row["status"], "engagement_failure")
            self.assertTrue(
                all(row["journal"]["status"] == "pass" for row in audit["revised"])
            )
            self.assertEqual(
                assembly.run(out, parts[::-1], 0.1, replay=True, **options),
                {**result, "replayed": True},
            )
