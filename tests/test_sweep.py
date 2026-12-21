import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from data_gen import sweep
from data_gen.cad import attachment, corpus, fingerprints, history, routes, session
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.run import attempt
from data_gen.strict import loads
from ops.path_sweep import clearance_cases

EXAMPLE = loads((ROOT / "examples/sweep.json").read_bytes())
PROGRAM = EXAMPLE["program"]
VALUES = EXAMPLE["values"]
BOUNDS = EXAMPLE["bounds"]
BEND = {
    "id": "hidden_elbow",
    "shape": [
        "bend",
        "=40-bend",
        "$bend",
        0,
        0,
        0,
        1,
        "=cos(45)",
        "=-sin(45)",
        0,
        "$bend",
        "$bore",
        90,
        1,
    ],
}
TASK = {
    "schema": "data-gen/task/1",
    "public": {
        "brief": "Route a hollow section with fixed inlet and outlet and variable bend and bore.",
        "bounds": BOUNDS,
        "parameters": {"bend": [10, 12], "bore": [2, 1.5]},
    },
    "private": {
        "regions": EXAMPLE["regions"],
        "required_bends": [BEND],
        "topology": {"cavities": 0, "handles": 1},
    },
}


class PathTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def probe(self, shape, **queries):
        folder = self.root / str(len(list(self.root.iterdir())))
        folder.mkdir()
        return session.measure(
            [{"id": "pipe", "op": "add", "shape": shape}],
            BOUNDS,
            VALUES,
            [],
            folder,
            **queries,
        )

    def test_tangent_frames_and_membership(self):
        shape = lower(PROGRAM, VALUES)[0][0]["shape"]
        pieces = sweep.route(shape)
        # Shared cross sections are interior, not a pair of coincident caps.
        self.assertGreater(
            sweep.margin(np.array([[30, 0, 2.5], [40, 10, 2.5]]), shape).min(), 0.49
        )
        self.assertEqual(len(pieces), 5)
        for i in (1, 3):
            arc = pieces[i]
            for angle, run, point in [
                (0, pieces[i - 1], pieces[i - 1].end),
                (arc.angle, pieces[i + 1], pieces[i + 1].start),
            ]:
                radial = arc.direction(angle)
                np.testing.assert_allclose(
                    arc.center + arc.radius * radial, point, atol=1e-10
                )
                np.testing.assert_allclose(
                    np.cross(arc.normal, radial), run.tangent, atol=1e-10
                )
        mid = np.array([30 + math.sqrt(50), 10 - math.sqrt(50), 0])
        points = np.array(
            [
                [5, 0, 0],
                [5, 2.5, 0],
                [-1, 2.5, 0],
                mid,
                mid + [0, 0, 2.5],
                mid + [0, 0, 3.1],
                [20, 10, 2.5],
                [40, 32.5, 25.1],
            ]
        )
        self.assertEqual(
            (sweep.margin(points, shape) > 0).tolist(),
            [False, True, False, False, True, False, False, False],
        )

    def test_trimmed_torus_support_beyond_kernel_box(self):
        # The slab distance alone missed both Z extrema by 0.09992 mm.
        _, shape, gap = list(clearance_cases(73249))[23]
        self.assertEqual(gap, 0.1)
        expected = [
            -36.8987797612,
            -39.6364381221,
            1.9700450442,
            16.8121502441,
            18.5019767117,
            25.2592681965,
        ]
        program = [{"id": "return", "op": "add", "shape": shape}]
        row = session.measure(program, expected, {}, [], self.root)
        self.assertEqual(row["status"], "pass")
        np.testing.assert_allclose(row["facts"]["bounds"], expected, atol=1e-7, rtol=0)
        # A mistakenly shortened envelope must not be accepted.
        wrong = expected.copy()
        wrong[2] += 0.09992
        wrong[5] -= 0.09992
        folder = self.root / "wrong"
        folder.mkdir()
        row = session.measure(program, wrong, {}, [], folder)
        self.assertEqual(row["checks"]["envelope"]["status"], "fail")

    def test_edit_replay_and_independent_gauges(self):
        folder = self.root / "run"

        def author(req):
            self.assertNotIn("hidden_elbow", str(req))
            return (
                {"tool": "submit"}
                if req["previous"]
                else {"tool": "build", "program": PROGRAM, "faces": {"kind": "Torus"}}
            )

        task = deepcopy(TASK)
        task["private"]["edit_scopes"] = {
            "bend": {
                "proof": "locality",
                "windows": [["box", 26, -4, -4, 18, 19, 8]],
                "minimum_change_mm3": 1,
            }
        }
        result = session.run(task, folder, author, "scripted", 2)
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(result["checked"], 4)
        checks = loads((folder / "edit-checks.json").read_bytes())
        self.assertEqual(len(checks), 2)
        for row in checks:
            self.assertEqual(row["proof"], "locality")
            self.assertEqual(row["outside_mm3"], 0)
            self.assertGreater(row["change_lower_bound_mm3"], 13)
            self.assertNotIn("common_mm3", row)
        original = history.recover(folder / "model.step", replay=True)["history"]
        self.assertNotIn("hidden_elbow", str(original))
        self.assertEqual(
            original["construction_graph"][0]["parameters"], ["bend", "bore"]
        )
        self.assertEqual(
            original["brep"]["surface_counts"], {"Cylinder": 6, "Torus": 4, "Plane": 2}
        )
        for i, setting in enumerate(original["tested_settings"]):
            bend, inner = setting["values"]["bend"], setting["values"]["bore"]
            length = 95 + (bend + 8) * (math.pi / 2 - 2)
            self.assertAlmostEqual(
                setting["volume_mm3"], math.pi * (9 - inner**2) * length, places=6
            )
            report = loads((folder / f"check-{i}/report.json").read_bytes())
            self.assertEqual(report["checks"]["required_bends"]["status"], "pass")
            self.assertEqual(report["crosscheck"]["disagreements"], 0)
            self.assertEqual(len(report["checks"]["sweep_geometry"]["faces"]), 12)
        bad = deepcopy(original)
        bad["operations"][0]["sweep"]["length_mm"] += 1
        with self.assertRaises(ValueError):
            attachment.validate(bad)
        bad = deepcopy(original)
        next(f for f in bad["brep"]["faces"] if "torus" in f)["torus"]["minor_mm"] = -1
        with self.assertRaises(ValueError):
            attachment.validate(bad)
        index = self.root / "index"
        corpus.initialize(index)
        self.assertEqual(corpus.add(index, folder)["settings"], 4)

    def test_fingerprints_ignore_sizes_but_distinguish_route_structure(self):
        def signature(shape):
            return fingerprints.architecture(
                {
                    "source": {"program": [{"op": "add", "shape": shape}]},
                    "operations": [{"shape": shape, "sweep": sweep.properties(shape)}],
                    "construction_graph": [{"operations": [0], "parameters": []}],
                }
            )

        shape = lower(PROGRAM, VALUES)[0][0]["shape"]
        for index, val, same in ((9, 12, True), (5, 1.25, True), (5, 0, False)):
            changed = shape.copy()
            changed[index] = val
            self.assertEqual(signature(changed) == signature(shape), same)
        self.assertNotEqual(signature(shape), signature([*shape[:-3], 60, 30, 0]))

    def test_bend_location_direction_and_size_are_checked(self):
        shape = PROGRAM[0]["shape"]
        result = self.probe(shape, required_bends=[BEND], faces={"kind": "Torus"})
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["face_page"]["total"], 4)
        self.assertEqual(result["checks"]["sweep_geometry"]["matched_faces"], 12)
        for slot, value in ((1, 30.1), (7, "=-cos(45)"), (11, 2.1), (12, 91), (13, 0)):
            wrong = deepcopy(BEND)
            wrong["shape"][slot] = value
            with self.subTest(slot=slot):
                self.assertEqual(
                    self.probe(shape, required_bends=[wrong])["status"], "fail"
                )
        self.assertEqual(
            self.probe(shape, required_bends=[BEND, {**BEND, "id": "duplicate"}])[
                "status"
            ],
            "fail",
        )
        with self.assertRaises(ValueError):
            routes.contract([{**BEND, "shape": [*BEND["shape"][:-1], True]}], VALUES)

    def test_invalid_turns_sections_and_self_contact(self):
        shape = lower(PROGRAM, VALUES)[0][0]["shape"]
        for i, v in ((5, 3), (5, -1), (9, 3), (9, 25), (6, 0), (13, 24)):
            bad = shape.copy()
            bad[i] = v
            with self.subTest(i=i), self.assertRaises(FeatureError):
                lower([{"id": "a", "op": "add", "shape": bad}], {})
        for bad in (
            shape[:-1],
            ["sweep", 0, 0, 0, 3, 2, 20, 0, 0, 6, 40, 0, 0],
            ["sweep", 0, 0, 0, 3, 2, 20, 0, 0, 6, 10, 0, 0],
        ):
            with self.assertRaises(FeatureError):
                lower([{"id": "a", "op": "add", "shape": bad}], {})
        cross = [
            "sweep",
            0,
            0,
            0,
            2,
            1,
            40,
            0,
            0,
            5,
            40,
            30,
            0,
            5,
            15,
            30,
            0,
            5,
            15,
            -10,
            0,
        ]
        row = self.probe(cross)
        self.assertEqual(row["status"], "unverified")
        self.assertTrue(row["sweep_error"]["sweep_self_contact"])

    def test_end_contact_and_clearance_are_checked_before_hollowing(self):
        for gap in (0, 0.0005, 0.01):
            shape = [
                "sweep",
                0,
                0,
                0,
                2,
                1,
                40,
                0,
                0,
                5,
                40,
                40,
                0,
                5,
                0,
                40,
                0,
                5,
                0,
                2 + gap,
                0,
            ]
            row = self.probe(shape)
            if gap < 0.001:
                self.assertEqual(row["status"], "unverified")
                self.assertTrue(
                    row["sweep_error"][
                        "sweep_self_contact"
                        if not gap
                        else "sweep_insufficient_clearance"
                    ]
                )
            else:
                self.assertEqual(row["checks"]["sweep_geometry"]["status"], "pass")

    def test_fit_repairs_bore_radius_with_swept_clearance(self):
        wrong = deepcopy(PROGRAM)
        wrong[0]["shape"][5] = 1.3
        chosen, result = session.act(
            {
                "tool": "fit",
                "variables": [
                    {"id": "route", "slot": 5, "choices": [1.5, "$bore", 2.3]}
                ],
                "regions": EXAMPLE["regions"],
            },
            wrong,
            {"bounds": BOUNDS, "parameters": {"bend": [10], "bore": [2]}},
            self.root,
        )
        self.assertGreater(result["selected"], 0)
        self.assertEqual(chosen, PROGRAM)

    def test_sweep_as_a_subtractive_passage(self):
        blank = {"id": "stock", "op": "add", "shape": ["box", 0, 0, 0, 40, 40, 12]}
        cut = {
            "id": "channel",
            "op": "cut",
            "shape": ["sweep", -2, 10, 6, 2, 0, 30, 10, 6, 8, 30, 42, 6],
        }
        channel = {
            "id": "clearance",
            "expect": "void",
            "shape": ["sweep", -1, 10, 6, 1.9, 0, 30, 10, 6, 8, 30, 41, 6],
        }
        spec = {
            "bounds": [0, 0, 0, 40, 40, 12],
            "regions": [channel],
            "topology": {"handles": 1, "cavities": 0},
        }
        result = session.evaluate([blank, cut], [{}], spec, self.root)
        self.assertEqual(result["status"], "passed_checks")
        row = loads((self.root / "check-0/report.json").read_bytes())
        self.assertAlmostEqual(
            row["facts"]["volume_mm3"],
            40 * 40 * 12 - 4 * math.pi * (44 + 4 * math.pi),
            places=6,
        )
        self.assertNotIn("sweep_geometry", row["checks"])

    def test_changed_measurements_block_release(self):
        def altered(case, root, timeout):
            row = attempt(case, root, timeout)
            row["checks"]["sweep_geometry"]["faces"][2]["major_mm"] += 0.3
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

    def test_thin_wall_at_elbow_not_on_straight_runs(self):
        tube = {
            "id": "pipe",
            "op": "add",
            "shape": ["sweep", 0, 0, 0, 3, 2, 30, 0, 0, 10, 30, 30, 0],
        }
        for thickness in (0.3, 0.7):
            reach = (17 + thickness) / math.sqrt(2)
            flat = {
                "id": "flat",
                "op": "cut",
                "shape": ["rotbox", 20 + reach, 10 - reach, -5, 10, 16, 10, -45],
            }
            folder = self.root / str(thickness)
            folder.mkdir()
            row = session.measure([tube, flat], [0, -3, -3, 33, 30, 3], {}, [], folder)
            wall = row["checks"]["wall_screen"]
            self.assertEqual(wall["status"], "fail" if thickness < 0.5 else "pass")
            if thickness < 0.5:
                self.assertEqual(wall["toroidal_faces"], 1)
                self.assertAlmostEqual(wall["measured_mm"], thickness, places=6)

    def test_shell_screen_and_stricter_contract(self):
        for bore, minimum, expected in (
            (2.7, 0.5, "fail"),
            (2.5, 0.5, "pass"),
            (2, 1.1, "fail"),
        ):
            shape = deepcopy(PROGRAM[0]["shape"])
            shape[5] = bore
            row = self.probe(shape, minimum_web_mm=minimum)
            self.assertEqual(row["status"], expected)
            self.assertEqual(row["checks"]["wall_screen"]["other_faces"], 0)

    def test_six_turns_and_reversed_path(self):
        points = [
            [0, 0, 0],
            [30, 0, 0],
            [30, 20, 0],
            [30, 20, 30],
            [60, 20, 30],
            [60, 40, 30],
            [60, 40, 60],
            [100, 40, 60],
        ]
        for i, path in enumerate((points, points[::-1])):
            shape = [
                "sweep",
                *path[0],
                2,
                1,
                *(v for p in path[1:-1] for v in [*p, 6]),
                *path[-1],
            ]
            folder = self.root / str(i)
            folder.mkdir()
            row = session.measure(
                [{"op": "add", "id": "tube", "shape": shape}],
                [0, -2, -2, 100, 42, 62],
                {},
                [],
                folder,
            )
            self.assertEqual(row["status"], "pass")
            self.assertEqual(row["checks"]["sweep_geometry"]["matched_faces"], 28)
            self.assertAlmostEqual(
                row["sweeps"][0]["length_mm"], 200 + 36 * (math.pi / 2 - 2)
            )
