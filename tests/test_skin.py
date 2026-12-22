import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen import loft, skin
from data_gen.cad import attachment, history, session, shortlist
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.local import margin
from data_gen.run import attempt
from data_gen.strict import loads

EXAMPLE = loads((ROOT / "examples/skin.json").read_bytes())
PROGRAM = EXAMPLE["program"]
VALUES = EXAMPLE["values"]
BOUNDS = EXAMPLE["bounds"]
HEADER = ["skin", 0, 0, 0, 0, 0, 1, 1, 0, 0, 6, 2, 1, 1, 3, 0, 0, 1]
ROW = [0, 0, 30, 0, 30, 15, 20, 21, 10, 21, 0, 15]
STRAIGHT = [*HEADER, 0, *ROW, 24, *ROW]
GUIDED = [*STRAIGHT, 0, 3, 0, 1, 0, 4, 0, 1]


def feature(s):
    return {"id": "body", "op": "add", "shape": s}


class SkinTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_interior_extremum_and_polynomial_moments(self):
        # The transverse parabola has its maximum at u=1/2. The guide
        # contributes 18t(1-t)^2, peaking at t=1/3, not a station.
        metrics = skin.properties(GUIDED)
        self.assertEqual(metrics["section_areas_mm2"], [540, 540])
        self.assertAlmostEqual(metrics["bounds"][4], 19.5 + 8 / 3, places=7)
        self.assertAlmostEqual(metrics["volume_mm3"], 13680)
        self.assertAlmostEqual(metrics["center_mm"][2], 24 * (540 / 2 + 360 / 30) / 570)
        row = session.measure([feature(GUIDED)], metrics["bounds"], {}, [], self.root)
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["checks"]["loft_geometry"]["differential_samples"], 36)
        self.assertAlmostEqual(row["facts"]["bounds"][4], 19.5 + 8 / 3, places=6)

    def test_membership_between_stations(self):
        rng = np.random.default_rng(721)
        x, t = rng.uniform(0.01, 0.99, (2, 500))
        y = 15 + 3 * x * (1 - x) * (6 + 24 * t * (1 - t) ** 2)
        pts = np.column_stack((30 * x, y, 24 * t))
        self.assertTrue(np.all(margin(pts + [0, 1e-6, 0], GUIDED) < 0))
        self.assertTrue(np.all(margin(pts - [0, 1e-6, 0], GUIDED) > 0))
        self.assertLess(max(abs(margin(pts, GUIDED))), 1e-10)
        self.assertGreater(margin(np.array([15, 7.5, 12]), GUIDED), 0)
        self.assertLess(margin(np.array([15, 7.5, 25]), GUIDED), 0)

    def test_shared_slope_on_unequal_spans(self):
        s = lower(PROGRAM, VALUES)[0][0]["shape"]
        s[31] = 12
        item = skin.parse(s)
        a, b = item.nets
        np.testing.assert_allclose(a[-1], b[0])
        np.testing.assert_allclose((a[-1] - a[-2]) / 4, (b[1] - b[0]) / 8)
        np.testing.assert_allclose((a[-1, 0] - a[-2, 0]) / 4, [0.2, 0.1])
        self.assertGreater(margin(np.array([18, 10, 12]), s), 0)
        for point, normal in skin.interfaces(s):
            self.assertAlmostEqual(math.hypot(*normal), 1)
            self.assertLess(abs(margin(point, s)), 1e-9)

    def test_hidden_collapse_and_star_condition(self):
        # Width 30-216t(1-t)^2 is positive at both ends and midpoint,
        # but reverses near t=1/3. No station or midpoint test suffices.
        bad = [*STRAIGHT, 0, 0, 4.5, 0, 0, 1, -4.5, 0]
        with self.assertRaisesRegex(FeatureError, "skin_fold"):
            lower([feature(bad)], {})
        # A collapse of just the cubic handles is also forbidden.
        with self.assertRaisesRegex(FeatureError, "skin_fold"):
            lower([feature([*STRAIGHT, 0, 3, 0, -9, 0, 4, 0, -9])], {})
        # Reversed correspondence collapses at a quarter span.
        with self.assertRaisesRegex(FeatureError, "skin_fold"):
            lower([feature([*HEADER, 0, *ROW, 24, *(-3 * x for x in ROW)])], {})

    def test_grammar_and_guide_budget(self):
        lower([feature(GUIDED)], {})
        for i, v in (
            (10, 6.0),
            (11, 2.0),
            (12, 1.0),
            (14, 1),
            (15, 3),
            (31, 0),
            (44, 0.0),
            (45, 6),
            (46, 11),
            (49, 3),
            (6, 0),
        ):
            bad = GUIDED.copy()
            bad[i] = v
            with self.subTest(i=i), self.assertRaises(FeatureError):
                lower([feature(bad)], {})
        for bad in (
            GUIDED[:-1],
            STRAIGHT[:-1],
            GUIDED + [0, 3, 0, 1],
            STRAIGHT + [0, 1, 0, 0] * 9,
        ):
            with self.assertRaises(FeatureError):
                lower([feature(bad)], {})

    def test_fit_only_dimensions(self):
        def variables(i):
            return shortlist.variables_for(
                [feature(GUIDED)], [{"id": "body", "slot": i, "choices": [0.1, 0.2]}]
            )

        for i in (10, 11, 12, 17, 44, 45, 48, 49):
            with self.assertRaises(ValueError):
                variables(i)
        for i in (1, 18, 22, 46, 47, 50, 51):
            self.assertTrue(variables(i))

    def test_all_cubic_and_imported_area(self):
        p = np.array(
            [
                [10, 0],
                [10, 7],
                [7, 10],
                [0, 10],
                [-7, 10],
                [-10, 7],
                [-10, 0],
                [-10, -7],
                [-7, -10],
                [0, -10],
                [7, -10],
                [10, -7],
            ]
        )
        q = p @ np.array([[1.15, 0.2], [-0.1, 1.2]]) + [2, 3]
        s = [
            *HEADER[:10],
            12,
            2,
            *([3, 0, 0] * 4),
            0,
            *p.ravel().tolist(),
            25,
            *q.ravel().tolist(),
            0,
            1,
            0.1,
            -0.2,
        ]
        row = session.measure(
            [feature(s)], skin.properties(s)["bounds"], {}, [], self.root
        )
        self.assertEqual(row["status"], "pass")
        report = loads((self.root / "preview/report.json").read_bytes())
        check = report["checks"]["loft_geometry"]
        face = next(f for f in check["faces"] if not f["cap"])
        face["integrated_area_mm2"] += 0.01
        with self.assertRaisesRegex(loft.LoftError, "skin_area"):
            loft.validate(s, report["facts"], check)

    def test_boolean_and_remaining_cubic(self):
        cut = {"id": "hole", "op": "cut", "shape": ["z", 18, 10, -1, 38, 2]}
        row = session.measure(
            [*PROGRAM, cut],
            BOUNDS,
            VALUES,
            [],
            self.root,
            required_cubics=EXAMPLE["required_cubics"],
        )
        self.assertEqual(row["status"], "pass")
        self.assertNotIn("loft_geometry", row["checks"])
        self.assertEqual(row["facts"]["boundary_euler"], 0)
        self.assertAlmostEqual(
            row["facts"]["volume_mm3"], 16636.48457142857 - 144 * math.pi, places=6
        )

    def test_differential_corruption_blocks_release(self):
        def corrupt(case, root, timeout):
            row = attempt(case, root, timeout)
            faces = row["checks"]["loft_geometry"]["faces"]
            next(f for f in faces if not f["cap"])["samples"][4][-1] += 0.001
            return row

        with patch.object(session, "attempt", side_effect=corrupt):
            result = session.evaluate(
                PROGRAM,
                [VALUES],
                {"bounds": BOUNDS, "regions": EXAMPLE["regions"]},
                self.root,
            )
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())

    def test_history_and_correspondence(self):
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "Adjust section width and guide slope independently.",
                "parameters": {"inset": [4, 5], "slope": [0.2, 0.1]},
                "bounds": BOUNDS,
            },
            "private": {
                "regions": EXAMPLE["regions"],
                "required_cubics": EXAMPLE["required_cubics"],
            },
        }
        actions = iter([{"tool": "build", "program": PROGRAM}, {"tool": "submit"}])
        root = self.root / "run"
        result = session.run(task, root, lambda _: next(actions), "scripted", 2)
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(result["checked"], 4)
        step = self.root / "portable.step"
        step.write_bytes((root / "model.step").read_bytes())
        record = history.recover(step, replay=True)["history"]
        self.assertEqual(record["brep"]["faces_with_support"], 10)
        self.assertEqual(len(record["operations"][0]["loft"]["panel_areas_mm2"]), 8)
        bad = deepcopy(record)
        bad["operations"][0]["loft"]["span_volumes_mm3"][0] += 1
        with self.assertRaises(ValueError):
            attachment.validate(bad)
        edge = next(e for e in record["brep"]["edges"] if e["curve"] == "BSpline")
        edge["cubic_controls_mm"][1][0] += 0.01
        with self.assertRaises(ValueError):
            attachment.validate(record)
