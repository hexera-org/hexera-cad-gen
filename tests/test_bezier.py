import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen import bezier
from data_gen.cad import attachment, corpus, cubics, history, session, shortlist
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.local import margin
from data_gen.program import resolve
from data_gen.run import attempt
from data_gen.strict import loads

EXAMPLE = loads((ROOT / "examples/bezier.json").read_bytes())
TURN = loads((ROOT / "examples/bezierturn.json").read_bytes())
PROGRAM = EXAMPLE["program"]
VALUES = EXAMPLE["values"]
BOUNDS = EXAMPLE["bounds"]


def arch(a=25, b=25, c=15, d=25):
    return [
        "bezier",
        0,
        0,
        0,
        5,
        6,
        5,
        0,
        1,
        35,
        0,
        1,
        35,
        10,
        3,
        a,
        b,
        0,
        c,
        d,
        0,
        5,
        10,
        1,
    ]


def feature(shape):
    return {"id": "part", "shape": shape, "op": "add"}


class BezierTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_polynomial_properties(self):
        # x=35-30t, y=10+45t(1-t). Independent parabola integrals.
        metrics = bezier.properties(arch())
        self.assertEqual(metrics["section_mm2"], 525)
        self.assertEqual(metrics["volume_mm3"], 2625)
        self.assertEqual(metrics["bounds"], [5, 0, 0, 35, 21.25, 5])
        self.assertAlmostEqual(metrics["center_mm"][1], (100 + 150 + 2025 / 30) / 35)
        length = 15 * (math.hypot(1, 1.5) + math.asinh(1.5) / 1.5)
        self.assertAlmostEqual(metrics["perimeter_mm"], length + 50)
        self.assertAlmostEqual(metrics["peak_curvatures_per_mm"][0], 0.1)
        turned = ["bezierturn", 2, -3, 8, 360, *arch()[5:]]
        result = bezier.properties(turned)
        self.assertAlmostEqual(result["volume_mm3"], 525 * 40 * math.pi)
        self.assertAlmostEqual(result["area_mm2"], (length + 50) * 40 * math.pi)
        self.assertAlmostEqual(result["center_mm"][2], 8 + metrics["center_mm"][1])

    def test_sign_on_both_sides_of_inflection(self):
        shape = arch(25, 22, 15, 2)
        t = np.linspace(0, 1, 503)[1:-1]
        y = 10 + 3 * t * (1 - t) * (12 - 20 * t)
        xy = np.column_stack((35 - 30 * t, y, np.ones_like(t)))
        self.assertTrue(np.all(margin(xy + [0, 1e-6, 0], shape) < 0))
        self.assertTrue(np.all(margin(xy - [0, 1e-6, 0], shape) > 0))
        self.assertLess(max(abs(margin(xy, shape))), 1e-10)
        for y in (0, 10, 21.25):
            self.assertLess(margin(np.array([0, y, 1]), arch()), 0)
        self.assertGreater(margin(np.array([20, 10, 1]), arch()), 0)

    def test_continuous_degeneracy_and_clearance(self):
        for bad in (
            arch(35, 10),
            arch(35, 10.0001),
            arch(25, 10, 15, 10),
            arch(5, 25, 35, 25),
            arch(-1, 25, 41, 25),
            arch(5.00001, 25, 34.99999, 25),
            arch(25, -4, 15, -4),
            arch(25, -10 / 3, 15, -10 / 3),
            arch(25, -3.333, 15, -3.333),
            arch(38, 5, 20, 20),  # crosses the preceding edge again
            ["bezierturn", 0, 0, 0, 360, *arch(25, 25, -30, 25)[5:]],
            ["bezierturn", 0, 0, 0, 180, *arch()[5:]],
            ["bezier3d", 0, 0, 0, 3, 0, 0, 1, 0, 0, 2, *arch()[5:]],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                resolve(bad, {})
        resolve(arch(25, -3.33, 15, -3.33), {})
        # Same projected crossing but above the trimmed vertical segment.
        resolve(arch(38, 9, 20, 20), {})

    def test_layout_and_wrap(self):
        good = arch()
        resolve(good, {})
        for i, val in ((5, 6.0), (5, 7), (8, 0), (14, 1), (17, 1), (20, 0.0), (23, 3)):
            bad = good.copy()
            bad[i] = val
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                resolve(bad, {})
        wrap = [*good[:6], *good[-3:], *good[6:-3]]
        self.assertEqual(bezier.properties(wrap)["volume_mm3"], 2625)
        with self.assertRaises(ValueError):
            resolve(good + [1, 2, 3], {})

    def test_solved_handles_and_reverse_branch(self):
        solutions = []
        steps, _ = lower(PROGRAM, {"handle": 8, "shoulder": 14}, solutions=solutions)
        self.assertEqual(solutions[0]["rank"], 18)
        self.assertEqual(steps[0]["shape"][18:21], [28, 26, 0])
        self.assertEqual(steps[0]["shape"][24:27], [12, 26, 0])
        bad = deepcopy(PROGRAM)
        bad[0]["constraints"][3] = ["smooth", 1, 2, 4]
        with self.assertRaisesRegex(FeatureError, "invalid_bezier_reference"):
            lower(bad, VALUES)
        bad = deepcopy(PROGRAM)
        bad[0]["constraints"][4][2] = 8
        with self.assertRaisesRegex(FeatureError, "reversed_tangent"):
            lower(bad, VALUES)

    def test_oblique_plane(self):
        shape = ["bezier3d", 10, 20, 30, 5, 2, 3, 4, -2, 5, 1, *arch()[5:]]
        metrics = bezier.properties(shape)
        row = session.measure([feature(shape)], metrics["bounds"], {}, [], self.root)
        self.assertEqual(row["status"], "pass")
        controls = row["checks"]["bezier_geometry"]["controls_mm"]
        np.testing.assert_allclose(controls, cubics.targets(shape), atol=1e-8)
        np.testing.assert_allclose(row["facts"]["center_mm"], metrics["center_mm"])

    def test_rotational_seam(self):
        row = session.measure(
            TURN["program"],
            TURN["bounds"],
            TURN["values"],
            TURN["regions"],
            self.root,
            required_cubics=TURN["required_cubics"],
        )
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["facts"]["boundary_euler"], 0)
        self.assertEqual(row["checks"]["wall_screen"]["spline_faces"], 1)
        report = row["checks"]["bezier_geometry"]
        report["controls_mm"][0].reverse()
        targets = cubics.contract(TURN["required_cubics"], TURN["values"])
        cubics.validate(targets, report)
        report["controls_mm"][0][1][0] += 0.01
        with self.assertRaises(ValueError):
            cubics.validate(targets, report)

    def test_boolean_trim_and_missing_rim(self):
        cut = {"id": "port", "op": "cut", "shape": ["z", 20, 8, -1, 8, 2]}
        for i, x in enumerate((20, 33)):
            tool = deepcopy(cut)
            tool["shape"][1:3] = [x, 8 if i == 0 else 22]
            folder = self.root / str(i)
            folder.mkdir()
            row = session.measure(
                [*PROGRAM, tool],
                BOUNDS,
                VALUES,
                [],
                folder,
                required_cubics=EXAMPLE["required_cubics"],
            )
            self.assertEqual(
                row["checks"]["required_cubics"]["status"], "fail" if i else "pass"
            )

    def test_minimum_radius_on_imported_trim(self):
        # The parabola's endpoints have radii > 50, but the interior
        # minimum is 10. A guard just above it must not pass.
        shape = arch()
        target = {
            "id": "top",
            "shape": ["cubic", 35, 10, 5, 25, 25, 5, 15, 25, 5, 5, 10, 5],
        }
        for radius, expected in ((9.999, "pass"), (10.001, "fail")):
            folder = self.root / expected
            folder.mkdir()
            target["minimum_radius_mm"] = radius
            row = session.measure(
                [feature(shape)],
                bezier.properties(shape)["bounds"],
                {},
                [],
                folder,
                required_cubics=[target],
            )
            self.assertEqual(row["checks"]["required_cubics"]["status"], expected)
        report = {"status": "pass", "controls_mm": [cubics.targets(shape)[1]]}
        with self.assertRaisesRegex(ValueError, "radius"):
            cubics.validate(cubics.contract([target], {}), report)
        for bad in (-1, 0, True, 0.0001):
            with self.assertRaises(ValueError):
                cubics.contract([{**target, "minimum_radius_mm": bad}], {})

    def test_thin_waist(self):
        row = session.measure(
            [feature(arch(25, -3, 15, -3))], [5, 0, 0, 35, 10, 5], {}, [], self.root
        )
        self.assertEqual(row["status"], "fail")
        check = row["checks"]["wall_screen"]
        self.assertEqual(check["spline_pair_faces"], 1)
        self.assertAlmostEqual(check["measured_mm"], 0.25)

    def test_shortlist_control(self):
        program = [feature(arch(25, 14, 15, 14))]
        for slot in (5, 8, 17):
            with self.assertRaises(ValueError):
                shortlist.variables_for(
                    program, [{"id": "part", "slot": slot, "choices": [0, 1]}]
                )
        space = [{"id": "part", "slot": i, "choices": [12, 20]} for i in (16, 19)]
        regions = [
            {"id": "top", "expect": "material", "shape": ["box", 19, 16, 1, 2, 1, 2]},
            {"id": "gap", "expect": "void", "shape": ["box", 5, 17, 1, 1, 1, 1]},
        ]
        ranked = shortlist.rank(program, space, [5, 0, 0, 35, 18, 5], regions, [{}])
        self.assertEqual(ranked["ranking"][0]["indices"], (1, 1))

    def test_replay_and_corruption(self):
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "Form two editable tangent cubic shoulders.",
                "bounds": BOUNDS,
                "parameters": {"handle": [10, 8], "shoulder": [12, 14]},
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
        step = self.root / "standalone.step"
        step.write_bytes((root / "model.step").read_bytes())
        record = history.recover(step, replay=True)["history"]
        self.assertEqual(record["brep"]["faces_with_support"], 7)
        self.assertEqual(record["brep"]["curve_counts"]["BSpline"], 4)
        self.assertEqual(record["operations"][0]["bezier"]["section_mm2"], 934)
        corpus.initialize(self.root / "index")
        self.assertEqual(corpus.add(self.root / "index", root)["settings"], 4)
        bad = deepcopy(record)
        bad["operations"][0]["bezier"]["peak_curvatures_per_mm"][0] += 0.01
        with self.assertRaises(ValueError):
            attachment.validate(bad)
        edge = next(e for e in record["brep"]["edges"] if e["curve"] == "BSpline")
        edge["cubic_controls_mm"][1][0] += 0.01
        with self.assertRaises(ValueError):
            attachment.validate(record)

    def test_reject_corrupted_trim_evidence(self):
        def corrupt(case, root, timeout):
            row = attempt(case, root, timeout)
            data = row["checks"]["bezier_geometry"]["controls_mm"]
            data[1] = data[0]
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
