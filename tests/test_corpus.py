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

    def test_empty_audit_and_limits(self):
        report = corpus.audit(self.index)
        self.assertEqual(report["exact_grids"], 0)
        self.assertFalse(report["truncated"])
        for limit in (-1, True, 65):
            with self.assertRaises(ValueError):
                corpus.audit(self.index, limit)

    def test_audit_does_not_chain_pair_evidence(self):
        for radius in (2, 3, 4):
            task = deepcopy(TASK)
            task["public"]["parameters"]["radius"] = [radius]
            corpus.add(self.index, self.build(str(radius), [STOCK, HOLE], task))
        with patch.object(corpus, "_compare") as compare:
            report = corpus.audit(self.index, 0)
            compare.assert_not_called()
            self.assertEqual(report["unexamined_pairs"], 3)
            self.assertTrue(report["truncated"])
            compare.side_effect = [
                {
                    "left": "a",
                    "right": "b",
                    "relation": relation,
                    "truncated": False,
                    "same_topology": True,
                    "same_architecture": True,
                }
                for relation in ("near_grid", "uncertain", "near_grid")
            ]
            report = corpus.audit(self.index)
        self.assertEqual(report["relations"], {"near_grid": 2, "uncertain": 1})
        self.assertEqual(report["unresolved_pairs"], 1)
        self.assertEqual(report["exact_grids"], 3)
        self.assertEqual(report["duplicate_groups"], [])
        self.assertFalse(report["novelty_established"])

    def test_compare_reordered_grid_is_read_only(self):
        a = corpus.add(self.index, self.build("first", [STOCK, HOLE]))
        task = deepcopy(TASK)
        task["public"]["parameters"]["radius"].reverse()
        b = corpus.add(
            self.index, self.build("second", [{**STOCK, "id": "body"}, HOLE], task)
        )
        before = corpus.stats(self.index)
        with patch.object(corpus, "_alignment") as worker:
            report = corpus.compare(self.index, a["design_id"], b["design_id"])
        worker.assert_not_called()
        self.assertEqual(report["relation"], "same_step_grid")
        self.assertEqual(report["copy_matching"], [[0, 1], [1, 0]])
        audit = corpus.audit(self.index)
        first, second = sorted([a["design_id"], b["design_id"]])
        self.assertEqual(
            audit["duplicate_groups"], [{"representative": first, "copies": [second]}]
        )
        self.assertEqual(audit["duplicate_designs"], 1)
        self.assertEqual(audit["compared_pairs"], 0)
        self.assertNotIn("secret_witness", json.dumps(report))
        self.assertEqual(before, corpus.stats(self.index))

    def test_compare_partial_and_truncated_grids(self):
        a = corpus.add(self.index, self.build("first", [STOCK, HOLE]))["design_id"]
        task = deepcopy(TASK)
        task["public"]["parameters"]["radius"] = [3]
        b = corpus.add(self.index, self.build("subset", [STOCK, HOLE], task))[
            "design_id"
        ]
        with patch.object(corpus, "MAX_ALIGNMENTS", 0):
            result = corpus.compare(self.index, a, b)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["relation"], "incomplete")
        result = corpus.compare(self.index, a, b)
        self.assertEqual(result["relation"], "partial_overlap")
        audit = corpus.audit(self.index)
        self.assertEqual(audit["relations"], {"partial_overlap": 1})
        self.assertEqual(audit["settings"], 3)
        self.assertEqual(result["copy_matching"], [[1, 0]])
        self.assertFalse(result["novelty_established"])
        with self.assertRaises(ValueError):
            corpus.compare(self.index, a, a)
        with self.assertRaises(ValueError):
            corpus.compare(self.index, a, "missing")
        with corpus.database(self.index, write=True) as db:
            db.execute("DELETE FROM settings WHERE design=? AND ordinal=1", (a,))
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            corpus.compare(self.index, a, b)

    def test_compare_requires_distinct_partners(self):
        edges = [
            {"left": i, "right": j, "relation": "aligned_copy"}
            for i, j in [(0, 0), (0, 1), (1, 0), (2, 0)]
        ]
        self.assertEqual(corpus._matching(edges, {"aligned_copy"}), [[0, 1], [1, 0]])

    def test_compare_rejects_corrupt_identical_solids(self):
        a, b = [
            corpus.add(self.index, self.build(name, [{**STOCK, "id": name}, HOLE]))[
                "design_id"
            ]
            for name in ("first", "second")
        ]
        with corpus.database(self.index, write=True) as db:
            db.execute("UPDATE solids SET step=?", (b"broken",))
        with self.assertRaisesRegex(ValueError, "corrupt stored"):
            corpus.compare(self.index, a, b)
        with self.assertRaisesRegex(ValueError, "corrupt stored"):
            corpus.audit(self.index, 0)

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
        audit = corpus.compare(self.index, original["design_id"], new["design_id"])
        self.assertEqual(audit["relation"], "no_close_match")
        self.assertTrue(audit["same_topology"] and audit["same_architecture"])
        self.assertEqual(len(audit["pairs"]), 4)

    def test_rotated_scaled_and_translated_bore(self):
        task = deepcopy(TASK)
        task["public"]["parameters"]["radius"] = [2]
        baseline = corpus.add(self.index, self.build("baseline", [STOCK, HOLE], task))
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
        audit = corpus.compare(self.index, result["design_id"], baseline["design_id"])
        self.assertEqual(audit["relation"], "aligned_grid")
        self.assertAlmostEqual(audit["pairs"][0]["scale"], 2)
        self.assertFalse(audit["same_architecture"])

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
        audit = corpus.compare(self.index, row["design_id"], original["design_id"])
        self.assertEqual(audit["relation"], "near_grid")
        self.assertFalse(audit["same_topology"])
        self.assertEqual(audit["copy_matching"], [])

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
