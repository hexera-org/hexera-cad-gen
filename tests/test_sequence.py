import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import attachment, corpus, finishing, history, session
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.run import attempt
from data_gen.strict import loads

EXAMPLE = loads((ROOT / "examples/sequence.json").read_bytes())
BOUNDS = EXAMPLE["bounds"]
VALUES = EXAMPLE["values"]
PROGRAM = EXAMPLE["program"]
STOCK, POCKET, INNER, LEFT, RIGHT = PROGRAM
LAND = {"id": "floor", "expect": "material", "shape": ["box", 11, 9, 0, 38, 22, 3]}
PRIVATE = {
    "regions": [LAND],
    "billet_milling": EXAMPLE["billet_milling"],
    "required_finishes": [
        {
            "id": "inside_corner",
            "shape": [
                "inner_fillet",
                "$inside",
                10,
                8,
                3,
                10,
                8,
                10,
                -1,
                0,
                0,
                0,
                -1,
                0,
            ],
        },
        {
            "id": "outer_corner",
            "shape": ["fillet", "$outside", 0, 0, 0, 0, 0, 10, 1, 0, 0, 0, 1, 0],
        },
        {
            "id": "right_corner",
            "shape": ["chamfer", "$bevel", 60, 40, 0, 60, 40, 10, -1, 0, 0, 0, -1, 0],
        },
    ],
}


class SequenceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_mixed_chain_and_history(self):
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "Provide rounded pocket clearance and asymmetric external edge treatments.",
                "bounds": BOUNDS,
                "parameters": {"inside": [2, 3, 3.5], "outside": [4], "bevel": [1.5]},
            },
            "private": {
                **PRIVATE,
                "edit_scopes": {
                    "inside": {
                        "mode": "add",
                        "minimum_change_mm3": 1,
                        "windows": [["box", 10, 8, 3, 40, 24, 7]],
                    }
                },
            },
        }
        folder = self.root / "session"
        actions = iter(
            [
                {
                    "tool": "build",
                    "program": PROGRAM[:2],
                    "edges": {"direction": [0, 0, 1], "concave": True},
                },
                {"tool": "edit", "steps": PROGRAM[2:]},
                {"tool": "submit"},
            ]
        )
        result = session.run(task, folder, lambda _: next(actions), "test", 3)
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(
            loads((folder / "turn-1/observation.json").read_bytes())["edge_page"][
                "total"
            ],
            4,
        )
        record = history.recover(folder / "model.step", replay=True)["history"]
        self.assertEqual(record["source"]["program"], PROGRAM)
        self.assertNotIn("inside_corner", str(record))
        for i, r in enumerate((2, 3, 3.5)):
            row = loads((folder / f"check-{i}/report.json").read_bytes())
            report = row["checks"]["edge_finish"]
            self.assertEqual(report["matched_faces"], 8)
            added = 4 * 7 * r * r * (1 - math.pi / 4)
            removed = 2 * 10 * 16 * (1 - math.pi / 4) + 10 * 1.5**2
            self.assertAlmostEqual(report["added_mm3"], added)
            self.assertAlmostEqual(report["removed_mm3"], removed)
            self.assertAlmostEqual(
                row["facts"]["volume_mm3"], 24000 - 40 * 24 * 7 + added - removed
            )
            self.assertEqual(row["checks"]["required_finishes"]["matched_faces"], 3)
            self.assertEqual(row["crosscheck"]["disagreements"], 0)
            for j, stage in enumerate(report["stages"], 2):
                self.assertEqual(stage["operation_index"], j)
                self.assertEqual(stage["feature"], PROGRAM[j]["id"])
                self.assertEqual(stage["excess_mm3"] + stage["missing_mm3"], 0)
                self.assertEqual(
                    stage,
                    record["construction_graph"][j]["finishes"][i]["verification"],
                )
        bad = deepcopy(record)
        bad["construction_graph"][2]["finishes"][1]["verification"][
            "operation_index"
        ] = 4
        with self.assertRaises(ValueError):
            attachment.validate(bad)
        index = self.root / "index"
        corpus.initialize(index)
        self.assertTrue(corpus.add(index, folder)["inserted"])
        (folder / "check-1/part-finish-2.step").write_bytes(
            (folder / "check-0/part-finish-2.step").read_bytes()
        )
        with self.assertRaisesRegex(ValueError, "finish artifact"):
            corpus.add(index, folder)

    def test_swapped_same_normal_rail_in_earlier_stage(self):
        pocket = {**POCKET, "shape": ["box", "=5+idx*30", 8, 3, 18, 24, 9], "repeat": 2}
        inner = {**INNER, "shape": ["edges", 2, 0, 0, 1, 1, "$place", 8, 6.5, 0.01]}
        result = session.evaluate(
            [STOCK, pocket, inner, {**LEFT, "shape": ["edges", 1, 0, 0, 1, 4]}],
            [{"place": 5}, {"place": 35}],
            {"bounds": BOUNDS, "regions": [LAND]},
            self.root,
        )
        self.assertEqual(result["status"], "unverified")
        self.assertTrue(result["selection_changed"])

    def test_expanded_indices_and_limits(self):
        slots = {
            **POCKET,
            "repeat": "$n",
            "shape": ["box", "=5+idx*25", 8, 3, 18, 24, 9],
        }
        a = {**LEFT, "shape": ["edges", 2, 0, 0, 1, 2, 0, 20, 5, 21]}
        b = {**RIGHT, "shape": ["edges", 1, 0, 0, 1, 2]}
        result = session.evaluate(
            [STOCK, slots, a, b],
            [{"n": 1}, {"n": 2}],
            {"bounds": BOUNDS, "regions": [LAND]},
            self.root,
        )
        self.assertEqual(result["status"], "passed_checks")
        record = history.recover(self.root / "model.step", replay=True)["history"]
        self.assertEqual(
            [
                r["verification"]["operation_index"]
                for r in record["construction_graph"][2]["finishes"]
            ],
            [2, 3],
        )
        for invalid in (
            [STOCK, a, b, a],
            [STOCK, a, b, POCKET],
            [STOCK, {**slots, "repeat": 62}, a, b],
            [
                STOCK,
                *[
                    {**a, "id": f"a{i}", "shape": ["edges", 2, 0, 0, 1, 1]}
                    for i in range(9)
                ],
            ],
            [STOCK, {**a, "shape": ["edges", 2, 0, 0, 1, 16]}, b],
        ):
            with self.assertRaises(FeatureError):
                lower(invalid, {})

    def test_incomplete_intermediate_evidence_blocks_release(self):
        def broken(case, directory, timeout):
            row = attempt(case, directory, timeout)
            row["checks"]["edge_finish"]["stages"][0]["added_mm3"] += 1
            return row

        with patch.object(session, "attempt", side_effect=broken):
            result = session.evaluate(
                PROGRAM, [VALUES], {"bounds": BOUNDS, **PRIVATE}, self.root
            )
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())

    def test_reselection_and_interacting_edges_fail_closed(self):
        repeat = {**LEFT, "id": "again"}
        row = session.measure([*PROGRAM[:-1], repeat], BOUNDS, VALUES, [], self.root)
        self.assertTrue(row["finish_error"]["edge_count_mismatch"])
        self.assertEqual(row["finish_error"]["source_index"], 4)
        other = self.root / "interacting"
        other.mkdir()
        first = {**LEFT, "shape": ["edges", 3, 0, 0, 1, 1, 0, 0, 5, 0.1]}
        second = {**RIGHT, "shape": ["edges", 1, 1, 0, 0, 1, 31.5, 0, 10, 0.1]}
        row = session.measure([STOCK, first, second], BOUNDS, {}, [], other)
        self.assertEqual(row["status"], "unverified")
        self.assertEqual(row["finish_error"]["source_index"], 2)
        with self.assertRaises(ValueError):
            session.measure(
                [STOCK],
                BOUNDS,
                {},
                [],
                self.root,
                edges={"concave": 1, "direction": [0, 0, 1]},
            )

    def test_signed_tools_match_actual_feature_indices(self):
        result = session.measure(PROGRAM, BOUNDS, VALUES, [], self.root)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(
            [r["source_index"] for r in result["checks"]["edge_finish"]["stages"]],
            [2, 3, 4],
        )
        trace = loads((self.root / "preview/report.json").read_bytes())["trace"]
        tools = finishing.tools(trace)[2:]
        self.assertEqual([t["op"] for t in tools], ["add"] * 4 + ["cut"] * 4)
        self.assertEqual(
            [t["operation_index"] for t in tools], [2] * 4 + [3] * 2 + [4] * 2
        )

    def test_milling_and_gauges_see_the_material_added_to_a_pocket(self):
        # A cutter that just clears the sharp box clips the internal radius.
        tool = {**EXAMPLE["billet_milling"]["access"][0], "tip_mm": [12, 10, 3]}
        corner = {
            "id": "corner",
            "expect": "void",
            "shape": ["box", 10.1, 8.1, 4, 0.4, 0.4, 1],
        }
        for i, program in enumerate((PROGRAM[:2], PROGRAM)):
            root = self.root / str(i)
            root.mkdir()
            result = session.measure(
                program,
                BOUNDS,
                VALUES,
                [corner],
                root,
                billet_milling={"access": [tool]},
            )
            for label in ("region:corner", "billet_milling"):
                self.assertEqual(
                    result["checks"][label]["status"], "fail" if i else "pass"
                )

    def test_private_internal_radius_and_orientation_are_not_interchangeable(self):
        for i, (kind, radius, expected) in enumerate(
            (
                ("inner_fillet", 3, "pass"),
                ("inner_fillet", 2, "fail"),
                ("fillet", 3, "fail"),
            )
        ):
            spec = {"bounds": BOUNDS, **deepcopy(PRIVATE)}
            spec["required_finishes"][0]["shape"][:2] = [kind, radius]
            case = {
                "id": str(i),
                "steps": lower(PROGRAM, VALUES)[0],
                "values": VALUES,
                **session._case_spec(spec, VALUES),
            }
            row = attempt(case, self.root, 30)
            self.assertEqual(row["checks"]["required_finishes"]["status"], expected)

    def test_all_eight_stages_survive_and_replay(self):
        chain = []
        for i, (x, y) in enumerate(
            ((10, 8), (10, 32), (50, 8), (50, 32), (0, 0), (0, 40), (60, 0), (60, 40))
        ):
            kind = "inner_fillet" if i < 4 else "fillet" if i < 6 else "chamfer"
            chain.append(
                {
                    "id": f"edge_{i}",
                    "op": kind,
                    "shape": [
                        "edges",
                        1 + i / 10,
                        0,
                        0,
                        1,
                        1,
                        x,
                        y,
                        6.5 if i < 4 else 5,
                        0.1,
                    ],
                }
            )
        result = session.evaluate(
            [STOCK, POCKET, *chain],
            [{}],
            {"bounds": BOUNDS, "regions": [LAND]},
            self.root,
        )
        self.assertEqual(result["status"], "passed_checks")
        record = history.recover(self.root / "model.step", replay=True)["history"]
        self.assertEqual(
            len([n for n in record["construction_graph"] if "finishes" in n]), 8
        )

    def test_fit_sizes_together_using_material_and_clearance(self):
        program = deepcopy(PROGRAM)
        for step in program[2:]:
            step["shape"][1] = 1
        public = {
            "brief": "Manage the corner reliefs.",
            "parameters": {},
            "bounds": BOUNDS,
        }
        gauges = [
            {
                "id": "keep",
                "expect": "material",
                "shape": ["box", 10.1, 8.1, 4, 0.5, 0.5, 4],
            },
            {
                "id": "clear",
                "expect": "void",
                "shape": ["box", 0.1, 0.1, 4, 0.5, 0.5, 4],
            },
            {"id": "bevel", "expect": "void", "shape": ["box", 59, 39, 4, 0.5, 0.5, 4]},
        ]
        variables = [
            {"id": step["id"], "slot": 1, "choices": [1, 1.5, 2, 3]}
            for step in program[2:]
        ]
        action = {"tool": "fit", "variables": variables, "regions": gauges}
        for invalid in ({"id": "stock", "slot": 4}, {"id": "relief", "slot": 5}):
            with self.assertRaises(ValueError):
                session.act(
                    {**action, "variables": [{**variables[0], **invalid}]},
                    program,
                    public,
                    self.root,
                )
        chosen, feedback = session.act(action, program, public, self.root)
        self.assertEqual(feedback["status"], "pass")
        self.assertEqual(feedback["screen"]["total"], 64)
        self.assertGreater(feedback["selected"], 0)
        self.assertEqual([step["shape"][1] for step in chosen[2:4]], [3, 3])
        self.assertGreaterEqual(chosen[-1]["shape"][1], 2)
