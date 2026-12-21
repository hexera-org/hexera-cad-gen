import json
import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import corpus, fingerprints, history, invention, session
from data_gen.strict import loads
from ops import alignment_sweep

from .test_session import HOLE, STOCK, TASK


class CorpusTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.index = self.root / "private"
        corpus.initialize(self.index)

    def build(self, name, program, task=TASK):
        folder = self.root / name
        actions = iter([{"tool": "build", "program": program}, {"tool": "submit"}])
        result = session.run(task, folder, lambda _: next(actions), "control", 2)
        self.assertEqual(result["status"], "passed_checks")
        return folder

    def test_unit_scale_roundoff_does_not_discard_correct_rotation(self):
        # Volume differs by ~4e-8 mm3 between two exports of the same solid.
        # Snapping the computed scale to one lost the successful alignment.
        case = list(alignment_sweep.cases(18327))[42]
        self.assertIsNone(alignment_sweep.check(case))

    def test_bounded_search_cannot_promote_a_truncated_result(self):
        folder = self.build("original", [STOCK, HOLE])
        corpus.add(self.index, folder)
        extra = {"id": "step", "op": "cut", "shape": ["box", 2, 2, 5, 2, 2, 3]}
        second = self.build("modified", [STOCK, HOLE, extra])
        with patch.object(corpus, "MAX_PAIRS", 0):
            report = corpus.add(self.index, second)
        self.assertTrue(report["truncated"])
        self.assertEqual(report["disposition"], "review")
        self.assertEqual(report["matches"], [])
        self.assertIsNone(report["structural_review_against"])

    def test_corrupt_stored_solid_and_missing_companion_block_intake(self):
        folder = self.build("run", [STOCK, HOLE])
        corpus.add(self.index, folder)
        with corpus.database(self.index, write=True) as db:
            db.execute("UPDATE solids SET step=?", (b"invalid",))
        with self.assertRaisesRegex(ValueError, "corrupt stored"):
            corpus.add(self.index, folder)
        (folder / "model.step.json").unlink()
        with self.assertRaises(ValueError):
            corpus.add(self.index, folder)
        self.assertEqual(corpus.stats(self.index)["designs"], 1)

    def test_duplicate_across_runs_and_non_nominal_hit(self):
        folder = self.build("first", [STOCK, HOLE])
        original = corpus.add(self.index, folder)
        self.assertEqual(original["disposition"], "screened")
        self.assertFalse(corpus.add(self.index, folder)["inserted"])
        renamed = self.build(
            "renamed", [{**STOCK, "id": "body"}, {**HOLE, "id": "pin"}]
        )
        duplicate = corpus.add(self.index, renamed)
        self.assertEqual(duplicate["disposition"], "review")
        self.assertEqual(
            [r["relation"] for r in duplicate["matches"]], ["same_step"] * 2
        )
        self.assertEqual(original["features"], duplicate["features"])
        changed = deepcopy(TASK)
        changed["public"]["parameters"]["radius"] = [4, 3]
        third = corpus.add(self.index, self.build("changed", [STOCK, HOLE], changed))
        self.assertEqual(third["disposition"], "review")
        self.assertTrue(
            any(
                row["setting"] == 1 and row["relation"] == "same_step"
                for row in third["matches"]
            )
        )
        neighbors = corpus.related(self.index, original["design_id"])
        self.assertEqual(len(neighbors["related"]), 2)
        nearby = corpus.neighbors(self.index, original["design_id"], 1)
        self.assertIn(third["design_id"], {r["design_id"] for r in nearby["neighbors"]})
        self.assertNotIn(
            original["design_id"], {r["design_id"] for r in nearby["neighbors"]}
        )
        stats = corpus.stats(self.index)
        self.assertEqual(
            (stats["designs"], stats["settings"], stats["screened"], stats["review"]),
            (3, 6, 1, 2),
        )
        self.assertEqual(
            corpus.lookup(self.index, original["design_id"]),
            {k: v for k, v in original.items() if k != "inserted"},
        )
        self.assertFalse(stats["novelty_established"])
        self.assertNotIn(
            b"secret_witness", (self.index / "corpus.sqlite3").read_bytes()
        )

    def test_dimension_variants_outside_geometric_window_still_flagged(self):
        original = corpus.add(self.index, self.build("before", [STOCK, HOLE]))
        wide = deepcopy(TASK)
        wide["public"]["bounds"][3] = 150
        stock = {**STOCK, "shape": ["box", 0, 0, 0, 150, 20, 6]}
        new = corpus.add(self.index, self.build("wide", [stock, HOLE], wide))
        self.assertEqual(new["matches"], [])
        self.assertEqual(new["disposition"], "review")
        self.assertEqual(new["structural_review_against"], original["design_id"])

    def test_rotated_scaled_and_translated_bore(self):
        task = deepcopy(TASK)
        task["public"]["parameters"]["radius"] = [2]
        corpus.add(self.index, self.build("baseline", [STOCK, HOLE], task))
        angle = math.radians(37)
        x = 30 * math.cos(angle) + 20 * math.sin(angle)
        y = 30 * math.sin(angle) + 20 * math.cos(angle)
        task["public"].update(
            bounds=[65 - x, 41 - y, 2, 65 + x, 41 + y, 14], parameters={"radius": [4]}
        )
        task["private"]["regions"] = [
            {"id": "core", "expect": "void", "shape": ["z", 65, 41, 2, 12, "$radius"]}
        ]
        program = [
            {**STOCK, "shape": ["rotbox", 65, 41, 2, 60, 40, 12, 37]},
            {**HOLE, "shape": ["z", 65, 41, 1, 14, "$radius"]},
        ]
        result = corpus.add(self.index, self.build("transformed", program, task))
        self.assertEqual(result["disposition"], "review")
        (match,) = result["matches"]
        self.assertEqual(match["relation"], "aligned_copy")
        self.assertAlmostEqual(match["scale"], 2)
        self.assertAlmostEqual(match["iou"], 1)
        self.assertEqual(match["symmetric_difference_mm3"], 0)

    def test_small_but_real_change_is_not_an_exact_copy(self):
        task = deepcopy(TASK)
        task["public"]["parameters"]["radius"] = [2]
        original = corpus.add(self.index, self.build("before", [STOCK, HOLE], task))
        pocket = {"id": "relief", "op": "cut", "shape": ["box", 2, 2, 5, 2, 2, 3]}
        row = corpus.add(self.index, self.build("after", [STOCK, HOLE, pocket], task))
        self.assertEqual(row["disposition"], "review")
        self.assertNotEqual(
            row["features"]["topology"], original["features"]["topology"]
        )
        (match,) = row["matches"]
        self.assertEqual(match["relation"], "near_overlap")
        self.assertGreater(match["symmetric_difference_mm3"], 0)

    def test_invalid_run_and_interrupted_insert_leave_no_partial_entry(self):
        folder = self.build("run", [STOCK, HOLE])
        original = corpus.competition._solid

        def fault(candidate, index):
            if index == 1 and (self.index / "corpus.sqlite3-journal").exists():
                raise ValueError("interrupted")
            return original(candidate, index)

        with (
            patch.object(corpus.competition, "_solid", side_effect=fault),
            self.assertRaisesRegex(ValueError, "interrupted"),
        ):
            corpus.add(self.index, folder)
        with corpus.database(self.index) as db:
            for table in ("designs", "solids", "settings", "space"):
                self.assertEqual(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0
                )
        (folder / "check-1/report.json").write_text("{}")
        with self.assertRaises(ValueError):
            corpus.add(self.index, folder)
        self.assertEqual(corpus.stats(self.index)["settings"], 0)

    def test_reordered_goal_grid_does_not_create_a_second_design(self):
        public = deepcopy(TASK["public"])
        public["parameters"]["center"] = [15, 17]
        private = deepcopy(TASK["private"])
        for gauge in private["regions"]:
            gauge["shape"][1] = "$center"
        hole = {**HOLE, "shape": ["z", "$center", 10, -1, 8, "$radius"]}
        for i in range(2):
            answers = iter(
                [
                    public,
                    private,
                    {"tool": "build", "program": [STOCK, hole]},
                    {"tool": "submit"},
                ]
            )
            folder = self.root / f"order-{i}"
            result = invention.generate(
                "test", folder, lambda *_, seq=answers: next(seq), "offline", 4
            )
            self.assertEqual(result["status"], "passed_checks")
            self.assertEqual(corpus.add(self.index, folder)["inserted"], not i)
            public["parameters"] = dict(reversed(public["parameters"].items()))
        self.assertEqual(corpus.stats(self.index)["designs"], 1)

    def test_graph_order_insensitivity_and_channel_separation(self):
        folder = self.build("part", [STOCK, HOLE])
        h = history.recover(folder / "model.step")["history"]
        graph = deepcopy(h["brep"])
        graph["faces"].reverse()
        for edge in graph["edges"]:
            edge["face_uses"] = [len(graph["faces"]) - 1 - i for i in edge["face_uses"]]
        self.assertEqual(fingerprints.topology(graph), fingerprints.topology(h["brep"]))
        graph["edges"][0]["curve"] = "Other"
        self.assertNotEqual(
            fingerprints.topology(graph), fingerprints.topology(h["brep"])
        )
        with self.assertRaises(ValueError):
            corpus.focus(self.index, "new task")
        previous = corpus.add(self.index, folder)
        cell = corpus.focus(self.index, "new task")
        self.assertNotEqual(cell, (1, 1))
        calls = []

        def planner(stage, req):
            calls.append(stage)
            self.assertNotIn(previous["design_id"], json.dumps(req))
            self.assertNotIn("secret_witness", json.dumps(req))
            if stage == "brief":
                self.assertIn(corpus.direction(cell), req["instructions"])
                return TASK["public"]
            self.assertNotIn(corpus.direction(cell), req["instructions"])
            if stage == "checks":
                return TASK["private"]
            return (
                {"tool": "submit"}
                if req["previous"]
                else {"tool": "build", "program": [STOCK, HOLE]}
            )

        root = self.root / "guided"
        result = invention.generate(
            "new task", root, planner, "scripted", 4, focus=cell
        )
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(calls, ["brief", "checks", "author", "author"])
        self.assertEqual(
            loads((root / "origin.json").read_bytes())["exploration_cell"], list(cell)
        )
        self.assertNotIn(b"exploration_cell", (root / "model.step.json").read_bytes())
        with self.assertRaises(ValueError):
            corpus.direction((1, "sensitive text"))
