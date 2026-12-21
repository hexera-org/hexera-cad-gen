import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import (
    attachment,
    constraints,
    construction,
    history,
    session,
    shortlist,
)
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.local import margin
from data_gen.strict import loads

PROBE = loads((ROOT / "examples/constrained-slot.json").read_bytes())
STOCK, SLOT = PROBE["program"]
VALUES = PROBE["values"]
TASK = {
    "schema": "data-gen/task/1",
    "public": {
        "brief": "Centered rectangular opening through Y, width along X and height along Z.",
        "bounds": PROBE["bounds"],
        "parameters": {"width": [12, 16], "height": [8, 10]},
    },
    "private": {
        "regions": PROBE["regions"],
        "topology": {"handles": 1, "cavities": 0},
        "openings": {"ymin": 1, "ymax": 1},
        "edit_scopes": {
            "width": {
                "windows": [["box", 11, -1, 6, 18, 22, 12]],
                "mode": "remove",
                "minimum_change_mm3": 1,
            }
        },
    },
}


class ConstraintTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_solver_diagnostics_and_invalid_restore_safety(self):
        rules = SLOT["constraints"]
        under = {**SLOT, "constraints": rules[:-1]}
        redundant = {**SLOT, "constraints": [*rules, ["du", 0, 1, 12]]}
        conflict = {**SLOT, "constraints": [*rules, ["du", 0, 1, 14]]}
        actions = iter(
            [
                {"tool": "build", "program": [STOCK, SLOT]},
                *(
                    {"tool": "edit", "steps": [step]}
                    for step in (under, redundant, conflict)
                ),
                {"tool": "submit"},
            ]
        )
        run = self.root / "trial"
        result = session.run(TASK, run, lambda _: next(actions), "offline", 5)
        self.assertEqual((result["status"], result["checked"]), ("passed_checks", 4))
        for n, code in enumerate(
            (
                "underconstrained_or_singular",
                "redundant_constraints",
                "constraint_conflict_or_no_convergence",
            ),
            2,
        ):
            row = loads((run / f"turn-{n}" / "observation.json").read_bytes())
            self.assertEqual((row["source_index"], row["code"]), (1, code))
            self.assertTrue(row["invalid_action"])
            if n == 2:
                self.assertEqual(row["degrees_of_freedom"], 1)
            elif n == 3:
                self.assertEqual(row["redundant_equations"], 1)
            else:
                self.assertGreater(row["max_residual_mm"], 0.1)
        record = history.recover(run / "model.step", replay=True)["history"]
        self.assertEqual(record["source"]["program"], [STOCK, SLOT])
        node = record["construction_graph"][1]
        self.assertEqual(node["parameters"], ["height", "width"])
        self.assertEqual(node["solutions"][0]["rank"], 8)
        self.assertEqual([s["setting_index"] for s in node["solutions"]], [0, 1, 2, 3])
        invalid = deepcopy(record)
        invalid["construction_graph"][1]["solutions"].pop()
        with self.assertRaisesRegex(ValueError, "solver evidence"):
            attachment.validate(invalid)
        for changes in (
            {"rank": 6, "equations": 6},
            {"source_index": True},
            {"condition_number": 1e7},
        ):
            invalid = deepcopy(record)
            invalid["construction_graph"][1]["solutions"][0].update(changes)
            with self.assertRaisesRegex(ValueError, "solver evidence"):
                attachment.validate(invalid)
        self.assertEqual(node["solutions"][0]["degrees_of_freedom"], 0)
        for case in record["tested_settings"]:
            w, h = case["values"]["width"], case["values"]["height"]
            self.assertAlmostEqual(case["volume_mm3"], 20 * (40 * 24 - w * h))
            self.assertEqual(case["boundary_euler"], 0)
        edited = construction.probe(record, {"width": 16, "height": 10})
        preview = session.measure(**edited, regions=PROBE["regions"], root=self.root)
        self.assertEqual(preview["status"], "pass")
        self.assertAlmostEqual(preview["facts"]["volume_mm3"], 16000)

    def test_non_linear_corner_and_revolution(self):
        # Two oblique right-angle segments and a parallel opposite edge.
        rectangle = {
            "id": "part",
            "op": "add",
            "shape": ["profile", 0, 0, 0, 3, 4, 0, 0, 3, 3, 0, 6, -3, 3],
            "constraints": [
                ["at", 0, 0, 0],
                ["at", 1, 3, 4],
                ["perpendicular", 0, 1, 1, 2],
                ["equal", 0, 1, 1, 2],
                ["parallel", 0, 1, 3, 2],
                ["parallel", 0, 3, 1, 2],
            ],
        }
        steps, _ = lower([rectangle], {})
        np.testing.assert_allclose(
            steps[0]["shape"][6:], [0, 0, 3, 4, -1, 7, -4, 3], atol=1e-8
        )
        row = session.measure([rectangle], [-4, 0, 0, 3, 7, 3], {}, [], self.root)
        self.assertEqual(row["status"], "pass")
        self.assertAlmostEqual(row["facts"]["volume_mm3"], 75)
        ring = {
            "id": "tube",
            "op": "add",
            "shape": ["revolve", 0, 0, 0, 360, 4, 4, 0, 8, 0, 8, 5, 4, 5],
            "constraints": [
                ["at", 0, 4, 0],
                ["horizontal", 0, 1],
                ["du", 0, 1, "$wall"],
                ["vertical", 1, 2],
                ["length", 1, 2, 6],
                ["horizontal", 2, 3],
                ["vertical", 3, 0],
            ],
        }
        other = self.root / "ring"
        other.mkdir()
        result = session.measure([ring], [-7, -7, 0, 7, 7, 6], {"wall": 3}, [], other)
        self.assertEqual(result["status"], "pass")
        self.assertAlmostEqual(result["facts"]["volume_mm3"], math.pi * 6 * (49 - 16))

    def test_oblique_hollow_section_world_coordinates(self):
        # N=(0,.6,.8), U=(1,0,0), V=(0,.8,-.6). The U hint is not orthogonal.
        hollow = [
            "profile3d",
            1,
            2,
            3,
            5,
            0,
            3,
            4,
            2,
            3,
            4,
            4,
            0,
            0,
            10,
            0,
            10,
            8,
            0,
            8,
            4,
            2,
            2,
            2,
            6,
            8,
            6,
            8,
            2,
        ]
        program = [{"id": "stock", "op": "add", "shape": hollow}]
        points = np.array([[2, 6.7, 2.6], [6, 6.7, 2.6], [6, 9, 8]])
        self.assertEqual((margin(points, hollow) > 0).tolist(), [True, False, False])
        row = session.measure(
            program,
            [1, 2, -1.8, 11, 11.4, 7],
            {},
            [
                {"id": "core", "expect": "void", "shape": ["sphere", 6, 6.7, 2.6, 1]},
                {
                    "id": "land",
                    "expect": "material",
                    "shape": ["sphere", 2, 6.7, 2.6, 0.5],
                },
            ],
            self.root,
        )
        self.assertEqual(row["status"], "pass")
        self.assertAlmostEqual(row["facts"]["volume_mm3"], 280)
        np.testing.assert_allclose(row["facts"]["center_mm"], [6, 6.7, 2.6], atol=1e-6)
        self.assertEqual(row["facts"]["boundary_euler"], 0)
        self.assertEqual(
            loads((self.root / "preview/report.json").read_bytes())["crosscheck"][
                "status"
            ],
            "consistent",
        )

    def test_constraint_validation_and_limits(self):
        for rule in (
            ["at", True, 1, 1],
            ["length", 0, 1, 0],
            ["parallel", 0, 1, 1, 1],
            ["at", 5, 1, 1],
            ["v", 0, "=1/0"],
            ["midpoint", 1, 1, 2],
            ["unsupported", 0],
            {},
            None,
        ):
            with self.subTest(rule=rule), self.assertRaises(FeatureError) as error:
                lower([STOCK, {**SLOT, "constraints": [rule]}], VALUES)
            self.assertEqual(error.exception.details["constraint_index"], 0)
        for hint in ([0, 0, 0], [0, 1, 0], [0, -1, 1e-8]):
            item = deepcopy(SLOT)
            item["shape"][8:11] = hint
            with self.assertRaises(FeatureError):
                lower([STOCK, item], VALUES)
        with self.assertRaises(FeatureError):
            lower([{**STOCK, "constraints": SLOT["constraints"]}], VALUES)
        with self.assertRaises(FeatureError):
            lower([STOCK, {**SLOT, "constraints": [["u", 0, 0]] * 65}], VALUES)

    def test_analytical_jacobian_matches_finite_differences(self):
        rules = [
            ["at", 0, 1, 3],
            ["u", 2, 5],
            ["v", 2, 3],
            ["length", 0, 1, 3],
            ["tangent", 0, 1, 2, 8, 3],
            ["midpoint", 0, 1, 2],
            ["du", 1, 2, 4],
            ["dv", 2, 3, 5],
            ["horizontal", 1, 2],
            ["vertical", 2, 3],
            ["mirror_u", 0, 1, 2],
            ["mirror_v", 2, 3, 4],
            *([kind, 0, 1, 2, 3] for kind in ("parallel", "perpendicular", "equal")),
        ]
        parsed = constraints._parse(rules, 4, float)
        points = np.array([[0.5, 1.0], [2.0, 4.0], [7.0, 1.0], [5.0, 8.0]])
        basis = np.eye(8).reshape(4, 2, 8)
        _, jac, _ = constraints._system(points, basis, parsed)
        for j in range(8):
            delta = basis[:, :, j] * 1e-5
            plus = constraints._system(points + delta, basis, parsed)[0]
            minus = constraints._system(points - delta, basis, parsed)[0]
            np.testing.assert_allclose(jac[:, j], (plus - minus) / 2e-5, atol=1e-8)

    def test_near_singular_solution_rejected_despite_small_residual(self):
        ill = {
            "id": "shape",
            "op": "add",
            "shape": ["profile", 0, 0, 0, 1, 4, 0, 0, 4, 0, 4, 4, 0.2, 4],
            "constraints": [
                ["at", 0, 0, 0],
                ["at", 1, 4, 0],
                ["at", 2, 4, 4],
                ["length", 0, 3, 4],
                ["v", 3, 4],
            ],
        }
        with self.assertRaisesRegex(
            FeatureError, "ill_conditioned_constraints"
        ) as error:
            lower([ill], {})
        self.assertLess(error.exception.details["max_residual_mm"], 1e-9)

    def test_signed_tangent_and_contact_foot(self):
        triangle = {
            "id": "part",
            "op": "add",
            "shape": ["profile", 0, 0, 0, 2, 3, 0, 0, 8, 0, 0, 6],
            "constraints": [
                ["at", 0, 0, 0],
                ["u", 1, 8],
                ["at", 2, 0, 6],
                ["tangent", 0, 1, 4, 3, "$radius"],
            ],
        }
        for radius in (2, 3, 4):
            steps, _ = lower([triangle], {"radius": radius}, require_all=True)
            height = steps[0]["shape"][9]
            self.assertAlmostEqual((24 - 4 * height) / math.hypot(8, height), radius)
        triangle["constraints"][-1] = ["tangent", 0, 1, 10, 3, 3]
        with self.assertRaisesRegex(FeatureError, "tangent_outside_segment"):
            lower([triangle], {})

    def test_fit_targets_not_indices_or_seeds(self):
        wrong = deepcopy(SLOT)
        wrong["constraints"][4][3] = "=width-1"
        target = {
            "id": "window",
            "constraint": 4,
            "slot": 3,
            "choices": ["=width-2", "$width", "=width+1"],
        }
        action = {"tool": "fit", "variables": [target], "regions": PROBE["regions"]}
        chosen, row = session.act(action, [STOCK, wrong], TASK["public"], self.root)
        self.assertEqual(chosen, [STOCK, SLOT])
        self.assertEqual((row["status"], row["selected"]), ("pass", 1))
        self.assertEqual(wrong["constraints"][4][3], "=width-1")
        for var in (
            {**target, "slot": 1},
            {**target, "constraint": True},
            {"id": "window", "slot": 12, "choices": [1, 2]},
        ):
            with self.assertRaises(ValueError):
                shortlist.variables_for([STOCK, SLOT], [var])

    def test_repeated_targets_and_expansion_budget(self):
        tri = {
            "id": "rib",
            "op": "add",
            "repeat": 3,
            "shape": ["profile", 0, 0, 0, 2, 3, 0, 0, 4, 0, 0, 4],
            "constraints": [["at", 0, 0, 0], ["at", 1, "=4+idx", 0], ["at", 2, 0, 4]],
        }
        steps, _ = lower([tri], {})
        self.assertEqual([s["shape"][8] for s in steps], [4, 5, 6])
        with self.assertRaisesRegex(FeatureError, "max_192"):
            lower([STOCK, {**SLOT, "repeat": 49}], VALUES)

    def test_invalid_parameter_edit_cannot_release(self):
        broken = deepcopy(SLOT)
        broken["constraints"][-1][-1] = "=height/(16-width)*4"
        actions = iter(
            [{"tool": "build", "program": [STOCK, broken]}, {"tool": "submit"}]
        )
        root = self.root / "trial"
        row = session.run(TASK, root, lambda _: next(actions), "test", 2)
        self.assertEqual(row["status"], "invalid_submission")
        self.assertFalse((root / "model.step").exists())
        self.assertFalse((root / "model.step.json").exists())
