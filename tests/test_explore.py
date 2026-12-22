import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from data_gen.cad import benchmark, explore, history, session
from data_gen.run import attempt
from data_gen.strict import key, loads

from .test_milling import TOOL
from .test_repair import BLIND, REGIONS
from .test_session import HOLE, STOCK, TASK

PUBLIC = TASK["public"]
GOOD = [STOCK, HOLE]
BAD = [STOCK, BLIND]
PROMOTE = {"tool": "promote", "turn": 1, "index": 0}
SUBMIT = {"tool": "submit"}


def compare(*programs, **options):
    return {
        "tool": "explore",
        "programs": list(programs),
        "regions": REGIONS,
        **options,
    }


class ExplorationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "session"
        self.requests = []

    def draft(self, *actions):
        def propose(request):
            self.requests.append(request)
            return actions[len(self.requests) - 1]

        return session.draft(PUBLIC, self.root, propose, "offline", len(actions))

    def read(self, name):
        return loads((self.root / name).read_bytes())

    def test_four_workers_and_local_failures(self):
        barrier = Barrier(4, timeout=5)

        def worker(case, root, *args, **kwargs):
            barrier.wait()
            if root.name == "candidate-0" and case["id"] == "setting-0":
                raise RuntimeError("/private/worker")
            return attempt(case, root, *args, **kwargs)

        with patch.object(explore, "attempt", side_effect=worker):
            self.draft(
                compare(GOOD, BAD, None, [{**STOCK, "id": "/tmp/file"}]), PROMOTE
            )
        feedback = self.requests[1]["feedback"]
        self.assertEqual(
            [r["status"] for r in feedback["candidates"]],
            ["unverified", "fail", "invalid", "invalid"],
        )
        self.assertEqual(feedback["frontier"], [])
        self.assertNotIn("promotable", feedback)
        self.assertNotIn("/private", str(feedback))
        self.assertNotIn("/tmp", str(feedback))
        self.assertTrue(self.read("turn-2/observation.json")["invalid_action"])

    def test_replay_and_submission_use_independent_workers(self):
        actions = iter(
            [
                compare(
                    GOOD, BAD, billet_milling={"access": [{**TOOL, "from": "auto"}]}
                ),
                PROMOTE,
                SUBMIT,
            ]
        )

        def propose(request):
            self.requests.append(request)
            return next(actions)

        with patch.object(explore, "attempt", wraps=attempt) as worker:
            result = session.run(TASK, self.root, propose, "offline", 3)
        self.assertEqual(worker.call_count, 6)
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(self.requests[1]["previous"], [])
        self.assertEqual(self.requests[1]["feedback"]["frontier"], [0])
        rejected = self.requests[1]["feedback"]["candidates"][1]
        self.assertEqual(rejected["defect"]["gauge"], "region:pin")
        self.assertGreater(rejected["defect"]["violation_mm3"], 0)
        self.assertEqual(len(rejected["defect"]["largest_centroid_mm"]), 3)
        self.assertEqual(rejected["blocked_target"], TOOL["id"])
        self.assertGreater(rejected["obstructions_mm3"]["zmax"]["cutter"], 0)
        self.assertEqual(
            self.requests[1]["feedback"]["promotable"], [{"turn": 1, "indices": [0]}]
        )
        self.assertEqual(self.requests[2]["feedback"]["restorable_turns"], [2])
        self.assertEqual(self.requests[2]["feedback"]["shared_sides"], ["zmax"])
        self.assertNotIn("secret_witness", json.dumps(self.requests))
        self.assertIn(
            "region:secret_witness", self.read("check-1/report.json")["checks"]
        )
        self.assertNotIn("preview", self.read("check-0/case.json"))
        self.assertEqual(
            self.read("evidence.json")["revision_id"], key(self.read("revisions.json"))
        )
        self.assertEqual(
            history.recover(self.root / "model.step", replay=True)["history"]["source"][
                "program"
            ],
            GOOD,
        )

    def test_snapshot_survives_other_build_and_restores(self):
        self.draft(
            {"tool": "build", "program": GOOD},
            compare("previous", BAD),
            {"tool": "edit", "steps": [BLIND]},
            {**PROMOTE, "turn": 2},
            {"tool": "restore", "turn": 3},
            {"tool": "restore", "turn": 4},
            SUBMIT,
        )
        revisions = self.read("revisions.json")
        self.assertEqual(revisions["active_turn"], 4)
        event = revisions["events"][2]
        self.assertEqual(
            (
                event["parent_turn"],
                event["from_turn"],
                event["exploration_turn"],
                event["candidate_index"],
            ),
            (1, 3, 2, 0),
        )
        self.assertEqual(
            [r["previous"] for r in self.requests],
            [[], GOOD, GOOD, BAD, GOOD, BAD, GOOD],
        )

    def test_exact_lowered_cases_only_and_uncached_promotion(self):
        equivalent = [STOCK, {**HOLE, "shape": ["z", 15, 10, -1, 8, "=radius+0"]}]
        action = compare(GOOD, equivalent)
        with patch.object(explore, "attempt", wraps=attempt) as worker:
            _, program = self.draft(
                action,
                action,
                {**action, "minimum_web_mm": 0.6},
                {**PROMOTE, "index": 1},
                SUBMIT,
            )
        self.assertEqual(program, equivalent)
        self.assertEqual(worker.call_count, 6)
        self.assertEqual(
            [
                (r["feedback"]["measurements"], r["feedback"]["reused"])
                for r in self.requests[1:4]
            ],
            [(2, 2), (0, 4), (2, 2)],
        )
        self.assertEqual(self.requests[1]["feedback"]["frontier"], [0, 1])

    def test_partial_recheck_cannot_replace_incumbent(self):
        def corrupt(case, folder, *args, **kwargs):
            row = attempt(case, folder, *args, **kwargs)
            if folder.name == "turn-3" and case["id"] == "setting-1":
                del row["checks"]["region:pin"]
            return row

        with patch.object(explore, "attempt", side_effect=corrupt):
            _, program = self.draft(
                {"tool": "build", "program": BAD},
                compare(GOOD, BAD),
                {**PROMOTE, "turn": 2},
                SUBMIT,
            )
        self.assertEqual(program, BAD)
        self.assertEqual(self.read("revisions.json")["active_turn"], 1)
        self.assertEqual(self.requests[-1]["feedback"]["status"], "unverified")

    def test_failed_measurements_retry_and_cannot_poison_snapshots(self):
        action = deepcopy(compare(GOOD, BAD))
        actions = iter([action, deepcopy(action), PROMOTE, SUBMIT])

        def propose(request):
            if request["feedback"]["calls_remaining"] == 3:
                action["programs"][0].clear()
                action["regions"][0]["shape"] = []
                request["feedback"]["promotable"].clear()
            return next(actions)

        with patch.object(explore, "attempt", wraps=attempt) as worker:
            _, program = session.draft(PUBLIC, self.root, propose, "offline", 4)
        self.assertEqual(worker.call_count, 8)
        self.assertEqual(program, GOOD)
        self.assertEqual(self.read("turn-2/observation.json")["reused"], 2)
        self.assertEqual(
            self.read("turn-3/setting-0/case.json")["spec"]["regions"][0]["id"], "pin"
        )

    def test_blind_accounting_no_first_build_credit(self):
        row = {"turns": 0}
        actions = [compare(GOOD, [], "previous"), PROMOTE, SUBMIT]
        with patch.object(benchmark.author, "adapter", side_effect=actions):
            _, program, first = benchmark._generate(
                PUBLIC,
                self.root,
                {"turns": 3, "timeout_seconds": 10},
                None,
                "author",
                row,
            )
        self.assertIsNone(first)
        self.assertEqual(program, GOOD)
        self.assertEqual(
            (row["turns"], row["invalid_turns"], row["batch_calls"]), (3, 1, 0)
        )
        self.assertEqual(
            (row["explored_programs"], row["exploration_measurements"]), (3, 2)
        )

    def test_malformed_contracts_and_references_never_dispatch(self):
        action = compare(GOOD, BAD)
        invalid = [
            compare(GOOD),
            compare(*([GOOD] * 5)),
            compare(GOOD, BAD, regions=[]),
            {**action, "values": {"radius": 2}},
            {**action, "private": {}},
            {**action, "sections": {"z": 2}},
            {**PROMOTE, "turn": True},
            {**PROMOTE, "index": False},
            PROMOTE,
            {**PROMOTE, "steps": [HOLE]},
        ]
        with patch.object(explore, "attempt") as worker:
            result, program = self.draft(*invalid)
        worker.assert_not_called()
        self.assertEqual(result["status"], "exhausted")
        self.assertIsNone(program)
        self.assertTrue(all(r["feedback"]["invalid_action"] for r in self.requests[1:]))

    def test_wrong_edit_and_noop_never_enter_frontier(self):
        fixed = [STOCK, {**HOLE, "shape": ["z", 15, 10, -1, 8, "=radius-radius+2"]}]
        self.draft(
            compare(GOOD, fixed, [STOCK], regions=REGIONS[1:]), {**PROMOTE, "index": 1}
        )
        feedback = self.requests[1]["feedback"]
        self.assertEqual(feedback["frontier"], [0])
        self.assertTrue(feedback["candidates"][1]["indistinguishable_edits"])
        self.assertEqual(feedback["candidates"][2]["code"], "unused_parameter")
        self.assertEqual(self.read("revisions.json")["events"], [])

    def test_private_rejection_despite_public_pass(self):
        action = compare(
            BAD,
            GOOD,
            regions=[
                {"id": "base", "expect": "material", "shape": ["box", 0, 0, 0, 3, 3, 6]}
            ],
        )
        actions = iter([action, PROMOTE, SUBMIT])
        result = session.run(TASK, self.root, lambda _: next(actions), "offline", 3)
        self.assertEqual(self.read("turn-2/observation.json")["status"], "pass")
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((self.root / "model.step").exists())

    def test_tradeoffs_and_joint_directions(self):
        row = {
            "status": "pass",
            "signature": (1,),
            "selection": (None, []),
            "volume_mm3": 30,
            "faces": 8,
            "operations": 2,
            "targets": {"tip": {"routes": {"zmin": {"status": "pass"}}}},
        }
        other = deepcopy(row)
        other.update(
            signature=(2,), targets={"tip": {"routes": {"zmax": {"status": "pass"}}}}
        )
        result = explore._summary([row, other])
        self.assertEqual(result["objectives"]["shared_direction_count"], 2)
        candidates = [
            {"index": i, "status": "pass", "objectives": {"volume": v, "directions": d}}
            for i, (v, d) in enumerate([(8, 2), (10, 1), (11, 2), (10, 1)])
        ]
        self.assertEqual(explore._frontier(candidates), [0, 1, 3])
