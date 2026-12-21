import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen import loft
from data_gen.cad import attachment, corpus, history, session, stations
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.run import attempt
from data_gen.strict import loads

EXAMPLE = loads((ROOT / "examples/loft.json").read_bytes())
PROGRAM = EXAMPLE["program"]
BOUNDS = EXAMPLE["bounds"]
VALUES = EXAMPLE["values"]
HEADER = ["loft", 0, 0, 0, 0, 0, 1, 1, 0, 0, 4]
BASE = [0, 0, 20, 0, 20, 20, 0, 20]
TOP = [5, 5, 15, 5, 15, 15, 5, 15]


class LoftTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_tapered_square_integrals_and_membership(self):
        shape = [*HEADER, 0, *BASE, 12, *TOP]
        props = loft.properties(shape)
        self.assertEqual(props["volume_mm3"], 2800)
        self.assertAlmostEqual(props["area_mm2"], 1280)
        np.testing.assert_allclose(props["center_mm"], [10, 10, 33 / 7])
        points = np.array([[1, 1, 1], [1, 1, 6], [3, 3, 6], [10, 10, 13], [15, 10, 12]])
        self.assertEqual(
            np.sign(loft.margin(points, shape)).tolist(), [1, -1, 1, -1, 0]
        )
        # Intermediate stations are not boundary caps.
        self.assertGreater(
            loft.margin(np.array([[10, 10, 12]]), [*shape, 24, *BASE])[0], 0
        )

    def test_fold_between_stations_and_limits(self):
        # Both ends and midpoint strictly convex, but all rails meet at 1/4.
        folded = [*HEADER, 0, *BASE, 12, *(-3 * x for x in BASE)]
        good = [*HEADER, 0, *BASE, 12, *TOP]
        for bad in (
            folded,
            good[:-1],
            [*HEADER, 0, *BASE, 0, *TOP],
            [*HEADER, 0, *BASE, 10, 0, 0, 10, 0, 1, 1, 0, 15],
            [*HEADER, 0, *BASE, 10, 5, 5, 5, 15, 15, 15, 15, 5],
            [*HEADER, 0, *BASE],
            [*HEADER[:7], 0, 0, 1, *good[10:]],
            [*HEADER[:10], 4.0, *good[11:]],
            [*HEADER, *(x for i in range(6) for x in [i, *BASE])],
        ):
            with self.subTest(shape=bad), self.assertRaises(FeatureError):
                lower([{"id": "a", "op": "add", "shape": bad}], {})

    def test_export_and_regenerate(self):
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "Form an asymmetric taper with editable intermediate section.",
                "parameters": {"inset": [5, 7], "rise": [21, 25]},
                "bounds": BOUNDS,
            },
            "private": {
                "regions": EXAMPLE["regions"],
                "topology": {"handles": 0, "cavities": 0},
            },
        }
        actions = iter(
            [
                {"tool": "build", "program": PROGRAM, "sections": {"z": 12}},
                {"tool": "submit"},
            ]
        )
        root = self.root / "run"
        task["private"]["required_sections"] = EXAMPLE["required_sections"]
        result = session.run(task, root, lambda _: next(actions), "scripted", 2)
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(result["checked"], 4)
        step = self.root / "standalone.step"
        step.write_bytes((root / "model.step").read_bytes())
        record = history.recover(step, replay=True)["history"]
        self.assertEqual(record["brep"]["faces_with_support"], 10)
        self.assertEqual(
            record["construction_graph"][0]["parameters"], ["inset", "rise"]
        )
        self.assertEqual(
            record["operations"][0]["loft"]["span_volumes_mm3"], [20720, 15120]
        )
        for i, row in enumerate(record["tested_settings"]):
            report = loads((root / f"check-{i}/report.json").read_bytes())
            self.assertEqual(report["crosscheck"]["disagreements"], 0)
            self.assertEqual(report["checks"]["required_sections"]["status"], "pass")
            self.assertEqual(len(report["checks"]["loft_geometry"]["faces"]), 10)
            self.assertAlmostEqual(
                row["volume_mm3"], report["trace"][0]["loft"]["volume_mm3"], places=5
            )
        changed = deepcopy(record)
        changed["operations"][0]["loft"]["panel_areas_mm2"][1] += 0.1
        with self.assertRaises(ValueError):
            attachment.validate(changed)
        corpus.initialize(self.root / "index")
        self.assertEqual(corpus.add(self.root / "index", root)["settings"], 4)

    def test_bad_correspondence_cannot_release(self):
        def altered(case, root, timeout):
            row = attempt(case, root, timeout)
            faces = row["checks"]["loft_geometry"]["faces"]
            faces[1]["vertices"] = faces[2]["vertices"]
            return row

        with patch.object(session, "attempt", side_effect=altered):
            result = session.evaluate(
                PROGRAM,
                [VALUES],
                {"bounds": BOUNDS, "regions": EXAMPLE["regions"]},
                self.root,
            )
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())

    def test_station_oblique_section_independent_of_construction(self):
        program = [
            {"id": "block", "op": "add", "shape": ["box", -10, -5, -10, 20, 10, 20]}
        ]
        bounds = [-10, -5, -10, 10, 5, 10]
        section = {
            "id": "sloped",
            "shape": ["station", 0, 0, 0, 1, 0, 2, 100 * math.sqrt(5), 1, 0],
            "area_tolerance_mm2": 0.01,
            "center_tolerance_mm": 0.02,
        }
        for i, change in enumerate((None, (7, 200), (2, 1), (8, 2), (9, 1), (3, 50))):
            target = deepcopy(section)
            if change:
                index, value = change
                target["shape"][index] = value
            folder = self.root / str(i)
            folder.mkdir()
            row = session.measure(
                program, bounds, {}, [], folder, required_sections=[target]
            )
            self.assertEqual(row["status"], "fail" if change else "pass")
            if not change:
                report = row["checks"]["required_sections"]
                report["measurements"][0]["center_mm"][2] = 0.01
                with self.assertRaises(ValueError):
                    stations.validate(stations.contract([target], {}), report)
        for bad in (
            [section] * 9,
            [{**section, "center_tolerance_mm": -1}],
            [{**section, "shape": ["station", 0, 0, 0, 0, 0, 0, 2, 1, 0]}],
        ):
            with self.assertRaises(ValueError):
                stations.contract(bad, {})

    def test_annular_and_disconnected_sections(self):
        # One transverse annulus, and two disconnected longitudinal strips.
        targets = [
            {
                "id": "bore",
                "shape": ["station", 0, 0, 5, 0, 0, 1, 21 * math.pi, 1, 1],
                "area_tolerance_mm2": 0,
                "center_tolerance_mm": 0,
            },
            {
                "id": "rails",
                "shape": ["station", 0, 0, 5, 0, 1, 0, 60, 2, 0],
                "area_tolerance_mm2": 0,
                "center_tolerance_mm": 0,
            },
        ]
        tube = {"id": "tube", "op": "add", "shape": ["ring_z", 0, 0, 0, 10, 2, 5]}
        row = session.measure(
            [tube], [-5, -5, 0, 5, 5, 10], {}, [], self.root, required_sections=targets
        )
        self.assertEqual(row["status"], "pass")
        self.assertEqual(len(row["checks"]["required_sections"]["measurements"]), 2)

    def test_loft_void_and_boolean_tool(self):
        shape = [
            *HEADER,
            -1,
            5,
            5,
            25,
            5,
            25,
            25,
            5,
            25,
            11,
            10,
            10,
            20,
            10,
            20,
            20,
            10,
            20,
        ]
        blank = {"id": "blank", "op": "add", "shape": ["box", 0, 0, 0, 30, 30, 10]}
        tool = {"id": "port", "op": "cut", "shape": shape}
        spec = {
            "bounds": [0, 0, 0, 30, 30, 10],
            "regions": [{"id": "clear", "expect": "void", "shape": shape}],
            "topology": {"handles": 1, "cavities": 0},
        }
        result = session.evaluate([blank, tool], [{}], spec, self.root)
        self.assertEqual(result["status"], "passed_checks")
        report = loads((self.root / "check-0/report.json").read_bytes())
        self.assertNotIn("loft_geometry", report["checks"])
        # Integrate (20-5*(z+1)/6)^2 over the stock height only.
        self.assertAlmostEqual(
            report["facts"]["volume_mm3"], 9000 - 10 * (225 + 625 / 108), places=6
        )

    def test_short_wall_on_spline_faces(self):
        for i, width in enumerate((0.3, 0.7)):
            section = [0, 0, 20, 0, 20, width, 0, width]
            shape = [*HEADER, 0, *section, 10, *section]
            folder = self.root / str(i)
            folder.mkdir()
            row = session.measure(
                [{"id": "transition", "op": "add", "shape": shape}],
                [0, 0, 0, 20, width, 10],
                {},
                [],
                folder,
            )
            wall = row["checks"]["wall_screen"]
            self.assertEqual(wall["spline_faces"], 4)
            self.assertEqual(wall["status"], "pass" if i else "fail")
            if not i:
                self.assertTrue(math.isclose(wall["measured_mm"], width, abs_tol=1e-7))
