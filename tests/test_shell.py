import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import attachment, corpus, history, session, shell, thickness
from data_gen.cad.language import FeatureError, lower
from data_gen.cad.shortlist import variables_for
from data_gen.isolation import ROOT
from data_gen.run import attempt
from data_gen.strict import loads

EXAMPLE = loads((ROOT / "examples/shell.json").read_bytes())
PROGRAM = EXAMPLE["program"]
BOUNDS = EXAMPLE["bounds"]
VALUES = EXAMPLE["values"]
PRIVATE = {k: EXAMPLE[k] for k in ("regions", "required_sections", "required_walls")}


def program(stock, t, *roles):
    return [
        {"op": "add", "id": "blank", "shape": stock},
        {"op": "shell", "id": "offset", "shape": ["walls", t, *roles]},
    ]


def probe(point, direction, size):
    return {
        "id": "sample",
        "shape": ["wall", *point, *direction, size],
        "tolerance_mm": 0.001,
    }


class ShellTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def measure(self, steps, bounds=BOUNDS, values=None, **options):
        root = self.root / str(len(list(self.root.iterdir())))
        root.mkdir()
        return session.measure(steps, bounds, values or {}, [], root, **options)

    def test_openings_sealed_core_and_billet(self):
        for roles in ([], [0], [1], [0, 1], [2], [2, 4], [3, 5]):
            steps = program(PROGRAM[0]["shape"], 2, *roles)
            with self.subTest(roles=roles):
                row = self.measure(steps)
                self.assertEqual(row["status"], "pass")
                check = row["checks"]["shell_geometry"]
                self.assertEqual(check["matched_faces"], 12 - len(roles))
                self.assertEqual(row["facts"]["boundary_euler"], 4 - 2 * len(roles))
                self.assertEqual(row["facts"]["shells"], 1 if roles else 2)
                self.assertEqual(check["open_roles"], roles)
                self.assertEqual(check["thicknesses_mm"], [2] * (6 - len(roles)))
                core = math.prod(
                    size - 4 + 2 * len(set(roles) & ends)
                    for size, ends in ((60, {3, 5}), (40, {2, 4}), (25, {0, 1}))
                )
                self.assertAlmostEqual(row["facts"]["volume_mm3"], 60000 - core)
        sealed = self.measure(program(PROGRAM[0]["shape"], 2), billet_milling={})
        self.assertEqual(sealed["status"], "fail")
        self.assertEqual(sealed["checks"]["billet_milling"]["sealed_cavities"], 1)

    def test_normal_thickness_is_not_radial_on_taper(self):
        shape = ["frustum", 0, 0, 0, 0, 0, 20, 8, 6]
        bounds = [-8, -8, 0, 8, 8, 20]
        wall = probe([7, 0, 10], [-1, 0, -0.1], 1)
        row = self.measure(program(shape, 1, 0, 1), bounds, required_walls=[wall])
        self.assertEqual(row["status"], "pass")
        self.assertAlmostEqual(
            row["checks"]["required_walls"]["measurements"][0]["measured_mm"], 1
        )
        self.assertAlmostEqual(
            shell.plan(shape, ["walls", 1, 0, 1])["cavity"][7], 8 - math.sqrt(1.01)
        )
        for t, limit in ((0.3, 0.5), (1, 1.2)):
            row = self.measure(program(shape, t, 0, 1), bounds, minimum_web_mm=limit)
            self.assertEqual(row["status"], "fail")
            self.assertEqual(row["checks"]["shell_minimum"]["status"], "fail")

    def test_planar_loft_and_curved_route(self):
        loft = [
            "loft",
            0,
            0,
            0,
            0,
            0,
            1,
            1,
            0,
            0,
            4,
            0,
            0,
            0,
            30,
            0,
            30,
            20,
            0,
            20,
            12,
            3,
            2,
            27,
            2,
            27,
            18,
            3,
            18,
        ]
        row = self.measure(program(loft, 1, 1), [0, 0, 0, 30, 20, 12])
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["checks"]["shell_geometry"]["matched_faces"], 11)
        route = ["sweep", 0, 0, 0, 3, 0, 30, 0, 0, 10, 30, 30, 0]
        r = 13 / math.sqrt(2)
        wall = probe([20 + r, 10 - r, 0], [-1, 1, 0], 1)
        for roles in ([], [0], [0, 1]):
            row = self.measure(
                program(route, 1, *roles), [0, -3, -3, 33, 30, 3], required_walls=[wall]
            )
            self.assertEqual(row["status"], "pass")
            length = 40 + 5 * math.pi
            self.assertAlmostEqual(
                row["facts"]["volume_mm3"],
                math.pi * (9 * length - 4 * (length - 2 + len(roles))),
                places=6,
            )

    def test_invalid_offsets_selectors_and_sources(self):
        box = PROGRAM[0]["shape"]
        invalid = [
            program(box, t, *roles)
            for t, roles in (
                (0, []),
                (-1, [0]),
                (12.5, []),
                (22, [1]),
                (1, [1, 2]),
                (2, [5, 2]),
                (1, [2, 5]),
                (1, [2, 3]),
                (2, [0, 0]),
                (1, [6]),
                (1, [True]),
                (1, ["$role"]),
            )
        ]
        invalid.extend(
            [
                program(["sphere", 0, 0, 0, 12], 1),
                program(["z", 0, 0, 0, 10, 3], 3, 1),
                program(["x", 0, 0, 0, 8, 4], 1, 2),
                program(
                    ["profile", 0, 0, 0, 8, 5, 0, 0, 20, 0, 6, 6, 20, 20, 0, 20], 1
                ),
                program(
                    [
                        "loft",
                        0,
                        0,
                        0,
                        0,
                        0,
                        1,
                        1,
                        0,
                        0,
                        4,
                        0,
                        0,
                        0,
                        30,
                        0,
                        30,
                        20,
                        0,
                        20,
                        12,
                        3,
                        2,
                        27,
                        3,
                        27,
                        18,
                        3,
                        18,
                    ],
                    1,
                    1,
                ),
                program(["sweep", 0, 0, 0, 3, 1, 30, 0, 0, 10, 30, 30, 0], 1, 1),
                program(["sweep", 0, 0, 0, 3, 0, 11, 0, 0, 10, 11, 20, 0], 1, 1),
                [PROGRAM[1]],
                [PROGRAM[0], PROGRAM[2], PROGRAM[1]],
                [{**PROGRAM[0], "repeat": 1}, PROGRAM[1]],
                [PROGRAM[0], {**PROGRAM[1], "repeat": 1}],
            ]
        )
        for steps in invalid:
            with self.subTest(steps=steps), self.assertRaises(FeatureError):
                lower(steps, {**VALUES, "role": 1})

    def test_later_port_and_tampered_history(self):
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "Open body with a side port.",
                "bounds": BOUNDS,
                "parameters": {"wall": [2, 3], "port": [4, 5]},
            },
            "private": {**PRIVATE, "topology": {"handles": 1, "cavities": 0}},
        }

        def author(req):
            self.assertNotIn("passage", str(req))
            return (
                {"tool": "submit"}
                if req["previous"]
                else {"tool": "build", "program": PROGRAM}
            )

        root = self.root / "run"
        result = session.run(task, root, author, "scripted", 2)
        self.assertEqual(result["status"], "passed_checks")
        step = self.root / "copy.step"
        step.write_bytes((root / "model.step").read_bytes())
        record = history.recover(step, replay=True)["history"]
        self.assertNotIn("required_walls", str(record))
        node = record["construction_graph"][1]
        self.assertEqual(node["parameters"], ["wall"])
        self.assertEqual(len(node["shells"]), 4)
        for i, item in enumerate(node["shells"]):
            case = root / f"check-{i}"
            report = loads((case / "report.json").read_bytes())
            self.assertEqual(item["verification"], report["checks"]["shell_geometry"])
            self.assertEqual(report["crosscheck"]["disagreements"], 0)
            self.assertTrue((case / "part-shell.step").is_file())
            self.assertEqual(item["verification"]["facts"]["boundary_euler"], 2)
        for field, bad in (
            ("missing_mm3", 0.1),
            ("thicknesses_mm", [3]),
            ("faces", []),
            ("step_sha256", "bad"),
        ):
            changed = deepcopy(record)
            changed["construction_graph"][1]["shells"][2]["verification"][field] = bad
            with self.assertRaises(ValueError):
                attachment.validate(changed)
        corpus.initialize(self.root / "index")
        self.assertEqual(corpus.add(self.root / "index", root)["settings"], 4)

    def test_final_wall_checks_are_independent_of_shell(self):
        # Same wall dimension without a shell. A channel cutting through the
        # measured interval must not be mistaken for continuous material.
        steps = [{"id": "base", "op": "add", "shape": ["box", 0, 0, 0, 20, 10, 5]}]
        bounds = [0, 0, 0, 20, 10, 5]
        witness = probe([10, 5, 0], [0, 0, 1], 5)
        row = self.measure(steps, bounds, required_walls=[witness])
        self.assertEqual(row["status"], "pass")
        for bad in (
            probe([10, 5, 0], [0, 0, 1], 4.9),
            probe([10, 5, 0], [0, 0, -1], 5),
            probe([10, 5, 0], [1, 0, 1], 5),
            probe([0, 0, 0], [0, 0, 1], 5),
        ):
            self.assertEqual(
                self.measure(steps, bounds, required_walls=[bad])["status"], "fail"
            )
        steps.append(
            {"id": "channel", "op": "cut", "shape": ["x", -1, 5, 2.5, 22, 0.8]}
        )
        row = self.measure(steps, bounds, required_walls=[witness])
        self.assertEqual(row["checks"]["required_walls"]["status"], "fail")
        wall = probe([0, 20, 12], [1, 0, 0], 2)
        row = self.measure(PROGRAM, values=VALUES, required_walls=[wall])
        self.assertEqual(row["checks"]["shell_geometry"]["status"], "pass")
        self.assertEqual(row["checks"]["required_walls"]["status"], "fail")
        for bad in (
            [{**wall, "tolerance_mm": -1}],
            [probe([0, 0, 1], [0, 0, 0], 1)],
            [wall] * 17,
        ):
            with self.assertRaises(ValueError):
                thickness.contract(bad, {})

    def test_untrusted_evidence_cannot_release(self):
        for i in range(3):

            def altered(case, root, timeout, i=i):
                row = attempt(case, root, timeout)
                if i == 0:
                    (root / case["id"] / "part-shell.step").write_bytes(b"not a step")
                elif i == 1:
                    row["checks"]["shell_geometry"]["faces"][1]["normal"][0] += 0.1
                else:
                    row["checks"]["required_walls"]["measurements"][0]["end_mm"][2] += (
                        0.1
                    )
                return row

            folder = self.root / str(i)
            folder.mkdir()
            with patch.object(session, "attempt", side_effect=altered):
                result = session.evaluate(
                    PROGRAM, [VALUES], {"bounds": BOUNDS, **PRIVATE}, folder
                )
            self.assertEqual(result["status"], "unverified")
            self.assertFalse((folder / "model.step").exists())

    def test_fit_wall_without_changing_opening(self):
        wrong = program(PROGRAM[0]["shape"], "=wall+2", 1)
        action = {
            "tool": "fit",
            "variables": [
                {
                    "id": "offset",
                    "slot": 1,
                    "choices": ["=wall-1", "$wall", "=wall+1", "=wall+30"],
                }
            ],
            "regions": EXAMPLE["regions"][:2],
        }
        chosen, feedback = session.act(
            action, wrong, {"bounds": BOUNDS, "parameters": {"wall": [2, 3]}}, self.root
        )
        self.assertGreater(feedback["selected"], 0)
        self.assertEqual(chosen[1]["shape"], ["walls", "$wall", 1])
        self.assertEqual(feedback["screen"]["scored"], 3)
        with self.assertRaises(ValueError):
            variables_for(wrong, [{"id": "offset", "slot": 2, "choices": [0, 1]}])

    def test_multi_finish_replay_preserves_shell_stage(self):
        steps = [
            *PROGRAM[:2],
            {"id": "round", "op": "fillet", "shape": ["edges", 1, 0, 0, 1, 4]},
            {"id": "inside", "op": "inner_fillet", "shape": ["edges", 1, 0, 0, 1, 4]},
        ]
        spec = {
            "bounds": BOUNDS,
            "regions": [
                {
                    "id": "clear",
                    "expect": "void",
                    "shape": ["box", 6, 6, "$wall", 48, 28, "=25-wall"],
                }
            ],
        }
        result = session.evaluate(steps, [{"wall": 2}, {"wall": 3}], spec, self.root)
        self.assertEqual(result["status"], "passed_checks")
        record = history.recover(self.root / "model.step", replay=True)["history"]
        graph = record["construction_graph"]
        for i in range(2):
            checks = loads((self.root / f"check-{i}/report.json").read_bytes())[
                "checks"
            ]
            self.assertEqual(
                graph[1]["shells"][i]["verification"], checks["shell_geometry"]
            )
            self.assertEqual(
                [node["finishes"][i]["verification"] for node in graph[2:]],
                checks["edge_finish"]["stages"],
            )

    def test_three_separate_openings_and_shell_as_final_step(self):
        steps = program(["prism", 0, 0, 0, 18, 16, 6, 0], "$wall", 2, 4, 6)
        radius = 9 * math.sqrt(3)
        spec = {
            "bounds": [-18, -radius, 0, 18, radius, 16],
            "regions": [
                {"id": "core", "expect": "void", "shape": ["z", 0, 0, 4, 8, 8]}
            ],
        }
        result = session.evaluate(steps, [{"wall": 1}, {"wall": 2}], spec, self.root)
        self.assertEqual(result["status"], "passed_checks")
        data = history.recover(self.root / "model.step", replay=True)["history"]
        self.assertEqual(data["measured_step"]["boundary_euler"], -2)
        self.assertEqual(
            data["construction_graph"][1]["shells"][0]["verification"]["step_sha256"],
            data["geometry_step_sha256"],
        )

    def test_swept_shell_replays_across_edits(self):
        steps = program(["sweep", 0, 0, 0, 3, 0, 30, 0, 0, 10, 30, 30, 0], "$wall", 1)
        spec = {
            "bounds": [0, -3, -3, 33, 30, 3],
            "regions": [
                {"id": "core", "expect": "void", "shape": ["x", 4, 0, 0, 10, 1.3]}
            ],
        }
        result = session.evaluate(steps, [{"wall": 1}, {"wall": 1.5}], spec, self.root)
        self.assertEqual(result["status"], "passed_checks")
        data = history.recover(self.root / "model.step", replay=True)["history"]
        self.assertEqual(data["brep"]["surface_counts"]["Torus"], 2)

    def test_rotated_sealed_shell_deterministic_replay(self):
        from ops.shell_sweep import cases

        _, shape, t, roles, bounds, _ = next(cases(62471))
        self.assertEqual(roles, [])
        point = [
            a + b * shape[4] / 2 for a, b in zip(shape[1:4], shape[5:8], strict=True)
        ]
        spec = {
            "bounds": bounds,
            "regions": [
                {"id": "void", "expect": "void", "shape": ["sphere", *point, 0.3]}
            ],
        }
        result = session.evaluate(
            program(shape, "$t"), [{"t": t}, {"t": t * 0.9}], spec, self.root
        )
        self.assertEqual(result["status"], "passed_checks")
        record = history.recover(self.root / "model.step", replay=True)["history"]
        self.assertEqual(record["measured_step"]["shells"], 2)
