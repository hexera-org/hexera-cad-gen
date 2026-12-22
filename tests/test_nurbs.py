import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen import loft, nurbs, skin
from data_gen.cad import attachment, history, radii, session, shortlist
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.local import margin
from data_gen.run import attempt
from data_gen.strict import loads
from ops.nurbs_sweep import direct

CONIC = loads((ROOT / "examples/nurbs.json").read_bytes())
PROFILE = loads((ROOT / "examples/nurbs-profile.json").read_bytes())
HEADER = [
    "nurbs",
    0,
    0,
    0,
    0,
    0,
    1,
    1,
    0,
    0,
    2,
    8,
    1,
    0.25,
    0.25,
    0.5,
    0.5,
    0.75,
    0.75,
    *([1, math.sqrt(0.5)] * 4),
]
LOOP = [12, 0, 12, 8, 0, 8, -12, 8, -12, 0, -12, -8, 0, -8, 12, -8]
ELLIPSE = [*HEADER, 10, *LOOP]


def feature(shape):
    return {"id": "part", "op": "add", "shape": shape}


class NurbsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_exact_ellipse_and_weight_scale(self):
        props = nurbs.properties(ELLIPSE)
        self.assertAlmostEqual(props["volume_mm3"], 960 * math.pi, places=9)
        self.assertEqual(props["bounds"], [-12, -8, 0, 12, 8, 10])
        np.testing.assert_allclose(props["center_mm"], [0, 0, 5], atol=1e-10)
        copy = ELLIPSE.copy()
        copy[19:27] = [2 * x for x in copy[19:27]]
        self.assertEqual(nurbs.properties(copy), props)
        t = np.linspace(0, math.tau, 507)
        p = np.column_stack((12 * np.cos(t), 8 * np.sin(t), np.full_like(t, 5)))
        self.assertLess(max(abs(margin(p, ELLIPSE))), 1e-10)
        self.assertTrue(np.all(margin(p * (1 + 1e-6), ELLIPSE) < 0))
        self.assertTrue(np.all(margin(p * (1 - 1e-6), ELLIPSE) > 0))

    def test_direct_recurrence_and_knot_edit(self):
        seen = set()
        for knot in (0.29, 0.32, 0.36):
            for weight in (0.9, 1.1):
                steps, _ = lower(PROFILE["program"], {"knot": knot, "weight": weight})
                s = steps[0]["shape"]
                item = nurbs.parse(s)
                seen.add(round(nurbs.properties(s)["volume_mm3"], 5))
                t = np.linspace(0, 0.99, 24)
                for p, lo, hi in zip(
                    item.sections[0], item.breaks[:-1], item.breaks[1:], strict=True
                ):
                    xy = direct(
                        np.array(s[35:]).reshape(-1, 2),
                        s[22:34],
                        s[13:22],
                        3,
                        lo + (hi - lo) * t,
                    )
                    np.testing.assert_allclose(
                        nurbs._jets(p, t)[0], xy, rtol=0, atol=1e-10
                    )
        self.assertEqual(len(seen), 6)

    def test_invalid_structure_and_knots(self):
        nurbs.parse(ELLIPSE)
        for i, value in (
            (10, 2.0),
            (11, 8.0),
            (12, 1.0),
            (10, 1),
            (11, 0),
            (12, 5),
            (13, 0),
            (13, 0.6),
            (14, 0.5),
            (17, 0.500001),
            (18, 1),
            (19, True),
            (20, 0),
            (22, -1),
            (21, 4),
            (27, 0),
            (6, 0),
        ):
            s = ELLIPSE.copy()
            s[i] = value
            with self.subTest(i=i, value=value), self.assertRaises(FeatureError):
                lower([feature(s)], {})
        for bad in (ELLIPSE[:-1], ELLIPSE + [1], ELLIPSE + [0] * 90):
            with self.assertRaises(FeatureError):
                lower([feature(bad)], {})

    def test_hidden_fold_and_double_winding(self):
        # One-turn end sections, but all rails meet at 1/4 height.
        bad = [*HEADER, 0, *LOOP, 20, *(-3 * x for x in LOOP)]
        bad[12] = 2
        with self.assertRaisesRegex(FeatureError, "fold"):
            lower([feature(bad)], {})
        s = [
            *HEADER[:11],
            16,
            1,
            *(i / 8 for i in range(1, 8) for _ in range(2)),
            *([1, math.sqrt(0.5)] * 8),
            10,
            *LOOP,
            *LOOP,
        ]
        with self.assertRaisesRegex(FeatureError, "winding"):
            lower([feature(s)], {})
        cusp = ELLIPSE.copy()
        cusp[30:32] = cusp[28:30]
        with self.assertRaises(FeatureError):
            lower([feature(cusp)], {})

    def test_elliptical_frustum(self):
        shape = [*HEADER, 0, *LOOP, 20, *(0.5 * x for x in LOOP)]
        shape[12] = 2
        data = nurbs.properties(shape)
        self.assertAlmostEqual(data["volume_mm3"], math.pi * 96 * 20 * 7 / 12, places=8)
        self.assertAlmostEqual(data["center_mm"][2], 20 * 11 / 28)
        self.assertGreater(margin(np.array([8.99, 0, 10]), shape), 0)
        self.assertLess(margin(np.array([9.01, 0, 10]), shape), 0)

    def test_small_quadratic_layout(self):
        shape = [
            *HEADER[:10],
            2,
            4,
            1,
            0.3,
            0.7,
            1,
            1,
            1,
            1,
            6,
            10,
            0,
            10,
            9,
            -10,
            6,
            -10,
            -9,
        ]
        props = nurbs.properties(shape)
        self.assertEqual(len(props["panel_areas_mm2"]), 6)
        result = session.measure([feature(shape)], props["bounds"], {}, [], self.root)
        self.assertEqual(result["status"], "pass")

    def test_panel_radius_ellipse_and_unsupported_body(self):
        steps = [feature(ELLIPSE)]
        self.assertEqual(radii.screen(steps, 5.31)["status"], "pass")
        self.assertEqual(radii.screen(steps, 5.34)["status"], "fail")
        self.assertEqual(radii.screen(steps * 2, 1)["status"], "unverified")
        self.assertEqual(
            radii.screen([feature(["box", 0, 0, 0, 1, 1, 1])], 1)["status"],
            "unverified",
        )
        for value in (0, -1, True, "1"):
            with self.assertRaises(ValueError):
                session.measure(
                    steps,
                    [-12, -8, 0, 12, 8, 10],
                    {},
                    [],
                    self.root,
                    minimum_panel_radius_mm=value,
                )

    def test_between_sample_violation(self):
        # The tightest bend lies between the imported grid's fractions.
        r = session.measure(
            PROFILE["program"],
            PROFILE["bounds"],
            PROFILE["values"],
            [],
            self.root,
            minimum_panel_radius_mm=4.85,
        )
        self.assertLess(
            r["checks"]["loft_geometry"]["sampled_max_abs_curvature_per_mm"], 1 / 4.85
        )
        self.assertEqual(r["checks"]["panel_radius"]["status"], "fail")
        self.assertEqual(r["status"], "fail")

    def test_twisted_principal_curvature_polynomials(self):
        q = np.array(LOOP).reshape(-1, 2) @ np.array([[0.85, 0.2], [-0.1, 0.8]]) + [
            1,
            3,
        ]
        s = [*HEADER, 0, *LOOP, 24, *q.ravel().tolist()]
        s[12] = 2
        u, v = np.random.default_rng(224).random((2, 100))

        def value(poly):
            return np.einsum(
                "ni,nj,ij->n",
                skin._basis(len(poly), v),
                skin._basis(poly.shape[1], u),
                poly,
            )

        for p in nurbs.parse(s).panels():
            d, t, b = map(value, radii._polynomials(p))
            k = nurbs.differential(p, u, v)[:, 6:]
            self.assertLess(k.prod(axis=1).min(), -1e-6)
            np.testing.assert_allclose(k.sum(axis=1), t / d**1.5, atol=1e-10)
            np.testing.assert_allclose(k.prod(axis=1), -((b / d) ** 2), atol=1e-10)

    def test_boolean_port(self):
        tool = ELLIPSE.copy()
        tool[3] = -1
        tool[27] = 12
        steps = [
            feature(["box", -20, -15, 0, 40, 30, 10]),
            {"id": "bore", "op": "cut", "shape": tool},
        ]
        row = session.measure(
            steps,
            [-20, -15, 0, 20, 15, 10],
            {},
            [{"id": "passage", "expect": "void", "shape": ["z", 0, 0, 0, 10, 7]}],
            self.root,
        )
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["facts"]["boundary_euler"], 0)
        self.assertAlmostEqual(
            row["facts"]["volume_mm3"], 12000 - 960 * math.pi, delta=0.02
        )
        self.assertNotIn("loft_geometry", row["checks"])

    def test_fit_slots(self):
        def space(slot):
            return shortlist.variables_for(
                PROFILE["program"],
                [{"id": "profile", "slot": slot, "choices": [0.3, 0.35]}],
            )

        for i in (10, 11, 12):
            with self.assertRaises(ValueError):
                space(i)
        for i in (14, 24, 35):
            self.assertTrue(space(i))

    def test_release_and_portable_evidence(self):
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "Adjust the width and offset of the elliptical throat.",
                "parameters": {"waist": [12, 13], "shift": [2, 1]},
                "bounds": CONIC["bounds"],
            },
            "private": {
                k: CONIC[k]
                for k in ("regions", "required_sections", "minimum_panel_radius_mm")
            },
        }
        actions = iter(
            [{"tool": "build", "program": CONIC["program"]}, {"tool": "submit"}]
        )
        root = self.root / "run"
        result = session.run(task, root, lambda _: next(actions), "scripted", 2)
        self.assertEqual(result["status"], "passed_checks")
        step = self.root / "portable.step"
        step.write_bytes((root / "model.step").read_bytes())
        self.assertIn(b"RATIONAL_B_SPLINE_SURFACE", step.read_bytes())
        record = history.recover(step, replay=True)["history"]
        self.assertEqual(len(record["tested_settings"]), 4)
        self.assertEqual(record["brep"]["curve_counts"], {"BSpline": 20})
        self.assertEqual(record["brep"]["faces_with_support"], 10)
        bad = deepcopy(record)
        bad["brep"]["edges"][0]["nurbs_samples"][3][4] += 0.01
        with self.assertRaises(ValueError):
            attachment.validate(bad)
        bad = deepcopy(record)
        bad["operations"][0]["shape"][20] = 0.9
        with self.assertRaises(ValueError):
            attachment.validate(bad)
        row = loads((root / "check-0/report.json").read_bytes())
        report = row["checks"]["loft_geometry"]
        next(f for f in report["faces"] if not f["cap"])["samples"][5][7] += 0.02
        with self.assertRaises(ValueError):
            loft.validate(record["operations"][0]["shape"], row["facts"], report)

    def test_changed_radius_evidence_stops_release(self):
        def corrupt(case, root, timeout):
            row = attempt(case, root, timeout)
            row["checks"]["panel_radius"]["panels"] -= 1
            return row

        spec = {k: CONIC[k] for k in ("bounds", "regions", "minimum_panel_radius_mm")}
        with patch.object(session, "attempt", side_effect=corrupt):
            result = session.evaluate(
                CONIC["program"], [CONIC["values"]], spec, self.root
            )
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())
