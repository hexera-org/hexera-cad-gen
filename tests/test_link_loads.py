import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import fourbar, link_sections, parallel_loads
from data_gen.cad import link_loads as loads
from data_gen.strict import key
from ops import drive_loads, load_diagnostics
from ops.mechanical_vision import make


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.p = loads.Policy()
        self.metrics = fourbar.analyze(
            [[0, 0], [0, 30], [120, 30], [120, 0]], [-25, 25], 45
        )

    def test_policy(self):
        self.assertEqual(
            key(drive_loads.load_plan()),
            "03ae3493102b74fa2cce9b7d887d70a9c9f3c6fc060a4835f9c5f19885dcf205",
        )
        for changes in (
            {"forces_n": (25, 25)},
            {"intervals": True},
            {"stations": 4},
            {"factor": 0.9},
            {"modulus_mpa": float("nan")},
            {"pin_density_g_cm3": 0},
            {"forces_n": (False,)},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.p, **changes)

    def test_parallelogram_closed_form(self):
        for f in (-100, 100):
            for deg in range(-25, 26):
                angle = math.radians(deg)
                result = loads.equilibrium(self.metrics, [140, 0], angle, f)
                tension = -20 * f / (30 * math.cos(angle))
                self.assertAlmostEqual(result["rod_n"], tension)
                self.assertAlmostEqual(result["input_nmm"], -20 * f)
                self.assertAlmostEqual(result["output_nmm"], 20 * f)
                self.assertAlmostEqual(
                    result["pin_n"][3],
                    math.hypot(tension + f * math.sin(angle), f * math.cos(angle)),
                )
                self.assertAlmostEqual(result["forces"]["lever"].imag, 20 * f / 30)
                self.assertLess(result["work_residual_nmm"], 1e-4)

    def test_nonparallel_load_and_zero_arm(self):
        metrics = fourbar.analyze([[0, 0], [0, 30], [120, 35], [120, 0]], [-20, 20], 35)
        row = loads.equilibrium(metrics, [140, 0], 0, 10)
        self.assertAlmostEqual(row["input_nmm"], -200 * 30 / 35)
        with self.assertRaises(ValueError):
            loads.equilibrium(metrics, [120, 0], 0, 1)

    def test_cut_and_bending(self):
        with TemporaryDirectory() as tmp:
            blob = make(
                [("add", ["box", 0, -1, 2, 30, 4, 3])], Path(tmp) / "link"
            ).read_bytes()
            rows = link_sections.scan(blob, [0, 0], [30, 0], [0, -1, 2, 30, 3, 5], 5)
        for row in rows:
            self.assertAlmostEqual(row["iz_mm4"], 16)
            self.assertAlmostEqual(row["it_mm4"], 9)
            self.assertAlmostEqual(row["offset_mm"], 1)
        stress = loads.stress(rows[2], complex(12, 8))
        self.assertAlmostEqual(stress["moment_nmm"], 132)
        self.assertAlmostEqual(stress["normal_mpa"], 17.5)
        self.assertAlmostEqual(
            loads.compliance(rows, 1 + 0j, 70000), 18 * (1 / 12 + 1 / 16) / 70000
        )
        short = loads.column(rows, 30, self.p)
        self.assertAlmostEqual(short["euler_n"], math.pi**2 * 70000 * 9 / 900)
        self.assertAlmostEqual(
            loads.column(rows, 60, self.p)["euler_n"], short["euler_n"] / 4
        )

    def test_bad_sections(self):
        with self.assertRaisesRegex(ValueError, "unbound"):
            link_sections.validate({}, {"request_id": "wrong"}, 3, 30)
        with self.assertRaisesRegex(ValueError, "end zones"):
            link_sections.stations([0, 0], [12, 0], 0, 1, 5)

    def test_sizing_matches_combined_stress(self):
        cut = {
            "remaining_mm": 15,
            "offset_mm": 2,
            "area_mm2": 12,
            "iz_mm4": 16,
            "fibres_mm": [-2, 2],
        }
        for force in (100 + 0j, 100j, 50 - 10j, 20 + 70j):
            width = loads.required_width(cut, force, 160)
            sized = dict(
                cut,
                area_mm2=3 * width,
                iz_mm4=3 * width**3 / 12,
                fibres_mm=[-width / 2, width / 2],
            )
            self.assertAlmostEqual(loads.stress(sized, force)["normal_mpa"], 160)
        with self.assertRaises(ValueError):
            loads.required_width(cut, 1j, 0)

    def test_refinement_must_bind_to_the_same_product(self):
        with self.assertRaisesRegex(ValueError, "different CAD"):
            load_diagnostics.compare({"product_id": "a"}, {"product_id": "b"}, self.p)
        with self.assertRaisesRegex(ValueError, "different exclusions"):
            load_diagnostics.compare(
                {"excluded": "build"}, {"excluded": "checks"}, self.p
            )

    def test_near_pivot_has_distinct_stations(self):
        _, points = link_sections.stations([0, 0], [32, 0], -2, 2, 65, inset=5.5)
        self.assertEqual([points[i][0] for i in (0, 32, 64)], [5.5, 16, 26.5])
        with self.assertRaises(ValueError):
            link_sections.stations([0, 0], [32, 0], -2, 2, 65, inset=-1)

    def test_excluded_drawing_cannot_get_credit(self):
        sample = {
            "screen_limit_n": 200,
            "limiting_mode": "lever_normal",
            "moving_mass_g": 12,
            "cases": [{"status": "pass"} for _ in self.p.forces_n],
        }
        rows = {
            f"{i}-{label}": sample for i in range(10) for label in ("nominal", "edit")
        }
        rows["0-edit"] = {"excluded": "build"}
        rows["1-edit"] = {
            **sample,
            "cases": [{"status": "reject"} for _ in self.p.forces_n],
        }
        summary = drive_loads.summarize(rows)
        self.assertEqual(summary["0"], {"status": "not_screened"})
        self.assertEqual(summary["1"]["passed_n"], [])
        self.assertEqual(summary["2"]["passed_n"], list(self.p.forces_n))

    def test_pin_and_bearing_are_separate(self):
        p = replace(self.p, stations=3, intervals=2)
        cuts = [
            {
                "station_mm": x,
                "remaining_mm": 30 - x,
                "area_mm2": 100,
                "iz_mm4": 10**4 / 12,
                "it_mm4": 10**4 / 12,
                "fibres_mm": [-5, 5],
                "offset_mm": 0,
            }
            for x in (6, 15, 24)
        ]
        sections = dict.fromkeys(("lever", "rod", "horn", "output"), cuts)
        pins = [
            {"name": f"pin_{i}", "diameter_mm": 5, "lands_mm": {"arm": 4}}
            for i in range(4)
        ]
        pins[1]["diameter_mm"] = 0.1
        r = loads.screen(self.metrics, [140, 0], sections, pins, p)
        self.assertEqual(r["limiting_mode"], "single_shear")
        self.assertEqual(r["critical"]["rod_buckling"]["direction"], 1)
        self.assertIn("single_shear", r["cases"][0]["failures"])
        pins[1].update(diameter_mm=5, lands_mm={"arm": 0.001})
        r = loads.screen(self.metrics, [140, 0], sections, pins, p)
        self.assertEqual(r["limiting_mode"], "bearing")
        data = {
            **r,
            "metrics": self.metrics,
            "output_mm": [140, 0],
            "pins": pins,
            "sections": sections,
        }
        parallel_loads.verify(data, p)
        # A wrong inertia on a rectangular slice must break agreement with
        # the independent width formula even when bearing governs the design.
        bad = {
            **r["critical"]["lever_normal"],
            "per_n": 1.1 * r["critical"]["lever_normal"]["per_n"],
        }
        with self.assertRaisesRegex(ValueError, "load envelope"):
            parallel_loads.verify(
                {**data, "critical": {**r["critical"], "lever_normal": bad}}, p
            )
        with self.assertRaisesRegex(ValueError, "load envelope"):
            parallel_loads.verify(
                {**data, "screen_limit_n": r["screen_limit_n"] * 1.01}, p
            )
        with self.assertRaisesRegex(ValueError, "upright"):
            parallel_loads.verify({**data, "output_mm": [140, 2]}, p)
        pins[0]["lands_mm"]["arm"] = -1
        with self.assertRaisesRegex(ValueError, "incomplete"):
            loads.screen(self.metrics, [140, 0], sections, pins, p)
