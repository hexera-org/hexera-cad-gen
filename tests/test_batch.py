import json
import subprocess
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest.mock import patch

from data_gen import live
from data_gen.cad import batch, benchmark, history, session
from data_gen.strict import loads

from .test_repair import BLIND, REGIONS
from .test_session import HOLE, STOCK, TASK

PUBLIC = TASK["public"]
PROGRAM = [STOCK, BLIND]
INSPECT = {"tool": "inspect"}
PREVIEW = {"tool": "preview", "steps": [HOLE]}


def calls(*queries):
    return {"tool": "batch", "calls": list(queries)}


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_overlapping_previews_in_source_order(self):
        barrier = Barrier(4, timeout=5)
        finished = Event()
        original = deepcopy(PROGRAM)

        def measure(program, bounds, values, regions, root, **kwargs):
            index = int(root.name.split("-")[1])
            program[0]["id"] = str(index)
            barrier.wait()
            if index == 3:
                finished.set()
            elif not finished.wait(5):
                raise ValueError
            return {"status": "pass", "index_seen": program[0]["id"], "values": values}

        with patch.object(session, "measure", side_effect=measure) as worker:
            program, feedback = session.act(
                calls(INSPECT, PREVIEW, INSPECT, PREVIEW), original, PUBLIC, self.root
            )
        self.assertEqual(program, PROGRAM)
        self.assertEqual(worker.call_count, 4)
        self.assertEqual(feedback["status"], "pass")
        self.assertEqual(
            [r["index_seen"] for r in feedback["results"]], ["0", "1", "2", "3"]
        )

    def test_independent_real_edits_and_sections(self):
        action = {
            **calls(
                {**PREVIEW, "values": {"radius": 3}, "sections": {"z": 3}},
                {**INSPECT, "values": {"radius": 3}, "faces": {"kind": "Cylinder"}},
                {**INSPECT, "regions": [], "values": {"radius": 2}},
                {**PREVIEW, "steps": [{**HOLE, "shape": []}]},
            ),
            "regions": REGIONS,
        }
        original = deepcopy(action)
        program, feedback = session.act(action, PROGRAM, PUBLIC, self.root)
        self.assertEqual(action, original)
        self.assertEqual(program, PROGRAM)
        self.assertEqual(feedback["status"], "unverified")
        rows = feedback["results"]
        self.assertEqual(
            [r["status"] for r in rows], ["pass", "fail", "pass", "invalid"]
        )
        self.assertEqual(rows[0]["trial_steps"], [HOLE])
        self.assertEqual(rows[1]["face_page"]["total"], 1)
        self.assertGreater(rows[1]["checks"]["region:pin"]["violation_mm3"], 0)
        self.assertNotIn("region:pin", rows[2]["checks"])
        self.assertEqual(rows[2]["requested_regions"], [])
        self.assertEqual(rows[3]["source_index"], 1)
        self.assertEqual(rows[3]["code"], "invalid_shape_array")
        self.assertNotIn("mask", rows[0]["sections"]["z"])
        local = loads((self.root / "call-0/observation.json").read_bytes())
        self.assertIn("mask", local["sections"]["z"])
        self.assertTrue((self.root / "call-0/sections.png").is_file())
        self.assertFalse((self.root / "sections.png").exists())
        self.assertFalse((self.root / "call-3/preview").exists())
        for i in range(3):
            case = loads((self.root / f"call-{i}/preview/case.json").read_bytes())
            self.assertEqual(case["steps"][1]["shape"][1], 15 if i == 0 else 16)
        for enabled in (True, False):
            request = {
                "instructions": "CAD",
                "feedback": feedback,
                "spec": {"bounds": PUBLIC["bounds"]},
            }
            wire = live._preview_body(request, "test", enabled)
            self.assertIsInstance(wire["input"], str)
            self.assertNotIn('"mask"', wire["input"])
            self.assertNotIn("secret_witness", wire["input"])

    def test_malformed_calls_and_worker_timeout_are_local(self):
        def measure(program, bounds, values, regions, root, **kwargs):
            if root.name == "call-1":
                raise subprocess.TimeoutExpired("/private/kernel", 30)
            if root.name == "call-2":
                raise RuntimeError("raw exception /tmp/private")
            return {"status": "pass"}

        with patch.object(session, "measure", side_effect=measure):
            _, row = session.act(
                calls(None, INSPECT, INSPECT, INSPECT), PROGRAM, PUBLIC, self.root
            )
        self.assertEqual(
            [r["status"] for r in row["results"]],
            ["invalid", "unverified", "unverified", "pass"],
        )
        self.assertNotIn("private", str(row))
        self.assertEqual(row["status"], "unverified")

    def test_size_and_no_incumbent(self):
        for bad in (None, {}, [], [INSPECT], [INSPECT] * 5):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                session.act({"tool": "batch", "calls": bad}, PROGRAM, PUBLIC, self.root)
        with self.assertRaises(ValueError):
            session.act(calls(INSPECT, INSPECT), [], PUBLIC, self.root)
        with self.assertRaises(ValueError):
            session.act(
                {**calls(INSPECT, INSPECT), "private": {}}, PROGRAM, PUBLIC, self.root
            )
        self.assertFalse(list(self.root.iterdir()))

    def test_no_nesting_state_changes_or_grid_escape(self):
        bad = [
            {"tool": tool}
            for tool in ("restore", "edit", "build", "submit", "batch", "repair", "fit")
        ]
        bad.extend(
            [
                {**INSPECT, "values": {"radius": 4}},
                {**INSPECT, "values": {}},
                {**INSPECT, "private": {}},
                {**INSPECT, "faces": {"near": "/tmp/input"}},
                {**INSPECT, "program": PROGRAM},
            ]
        )
        with patch.object(session, "measure") as worker:
            for i in range(0, len(bad), 4):
                folder = self.root / str(i)
                folder.mkdir()
                program, row = session.act(
                    calls(*bad[i : i + 4]), PROGRAM, PUBLIC, folder
                )
                self.assertEqual(program, PROGRAM)
                self.assertTrue(row["invalid_action"])
                self.assertTrue(all(r["invalid_action"] for r in row["results"]))
                self.assertNotIn("/tmp", str(row))
            worker.assert_not_called()

    def test_one_turn_no_revision_and_explicit_edit(self):
        actions = iter(
            [
                {"tool": "build", "program": PROGRAM},
                {**calls(INSPECT, PREVIEW), "regions": REGIONS},
                {"tool": "edit", "steps": [HOLE]},
                {"tool": "submit"},
            ]
        )
        requests = []

        def propose(request):
            requests.append(request)
            return next(actions)

        folder = self.root / "session"
        result = session.run(TASK, folder, propose, "scripted", 4)
        self.assertEqual((result["status"], result["turns"]), ("passed_checks", 4))
        self.assertEqual(
            [r["feedback"]["calls_remaining"] for r in requests], [4, 3, 2, 1]
        )
        self.assertNotIn("secret_witness", json.dumps(requests))
        self.assertEqual(requests[2]["previous"], PROGRAM)
        self.assertEqual(requests[2]["feedback"]["status"], "fail")
        self.assertEqual(requests[2]["feedback"]["restorable_turns"], [1])
        self.assertEqual(
            requests[3]["feedback"]["history"][1]["batch_statuses"], ["fail", "pass"]
        )
        revisions = loads((folder / "revisions.json").read_bytes())
        self.assertEqual([r["turn"] for r in revisions["events"]], [1, 3])
        self.assertEqual(revisions["events"][-1]["parent_turn"], 1)
        record = history.recover(folder / "model.step", replay=True)["history"]
        self.assertEqual(record["source"]["program"], [STOCK, HOLE])

    def test_passing_preview_never_submits_trial(self):
        actions = iter(
            [
                {"tool": "build", "program": PROGRAM},
                calls(PREVIEW, {**PREVIEW, "values": {"radius": 3}}),
                {"tool": "submit"},
            ]
        )
        root = self.root / "session"
        result = session.run(TASK, root, lambda _: next(actions), "scripted", 3)
        self.assertEqual(
            loads((root / "turn-2/observation.json").read_bytes())["status"], "pass"
        )
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((root / "model.step").exists())

    def test_bounded_feedback_preserves_failure(self):
        large = {
            "status": "fail",
            "checks": {"region:wrong": {"status": "fail", "violation_mm3": 2}},
            "face_page": {"faces": [1] * 20000},
        }
        with patch.object(
            session, "measure", side_effect=[deepcopy(large), deepcopy(large)]
        ):
            _, feedback = session.act(
                calls(INSPECT, INSPECT), PROGRAM, PUBLIC, self.root
            )
        for r in feedback["results"]:
            self.assertTrue(r["truncated"])
            self.assertEqual(r["failed"], ["region:wrong"])
            self.assertLess(len(json.dumps(r)), batch.MAX_FEEDBACK)
        self.assertEqual(
            len(
                loads((self.root / "call-0/observation.json").read_bytes())[
                    "face_page"
                ]["faces"]
            ),
            20000,
        )

    def test_blind_accounting_counts_partial_invalid_turn(self):
        actions = [
            {"tool": "build", "program": [STOCK, HOLE]},
            calls(INSPECT, {**INSPECT, "values": {"radius": 3.125}}),
            {"tool": "submit"},
        ]
        row = {"turns": 0}
        with patch.object(benchmark.author, "adapter", side_effect=actions) as adapter:
            _, program, first = benchmark._generate(
                PUBLIC,
                self.root / "draft",
                {"turns": 3, "timeout_seconds": 10},
                None,
                "author",
                row,
            )
        self.assertEqual((row["turns"], row["invalid_turns"]), (3, 1))
        self.assertEqual(row["batch_calls"], 2)
        self.assertEqual(first, program)
        final = adapter.call_args.args[1]
        self.assertNotIn("3.125", json.dumps(final))
        self.assertEqual(
            [r["status"] for r in final["feedback"]["results"]], ["pass", "invalid"]
        )

    def test_repair_challengers_overlap_and_ties_keep_order(self):
        sync = Barrier(2, timeout=5)
        done = Event()
        public = {**PUBLIC, "parameters": {"radius": [2]}}

        def measure(program, bounds, values, regions, root, **options):
            branch = root.parent.name
            if branch != "branch-0":
                sync.wait()
                if branch == "branch-1":
                    if not done.wait(5):
                        raise ValueError
                else:
                    done.set()
            checks = {
                k: {"status": "pass"}
                for k in (
                    "single_solid",
                    "closed_incidence",
                    "roundtrip",
                    "envelope",
                    "effective_steps",
                    "wall_screen",
                )
            }
            baseline = branch == "branch-0"
            status = "fail" if baseline else "pass"
            checks["region:pin"] = {
                "status": status,
                "violation_mm3": int(baseline),
                "fixture_mm3": 1,
            }
            return {"checks": checks, "status": status, "facts": {}}

        action = {
            "tool": "repair",
            "patches": [[HOLE], [{**HOLE, "shape": ["z", 15, 10, -2, 10, "$radius"]}]],
            "regions": REGIONS[:1],
        }
        with (
            patch.object(session, "measure", side_effect=measure),
            patch("data_gen.cad.repair.measurement_key", return_value="test"),
        ):
            program, row = session.act(action, PROGRAM, public, self.root)
        self.assertEqual(row["selected"], 1)
        self.assertEqual(program, [STOCK, HOLE])
        self.assertEqual([t["index"] for t in row["trials"]], [0, 1, 2])
        self.assertTrue(all(t["eligible"] for t in row["trials"]))
