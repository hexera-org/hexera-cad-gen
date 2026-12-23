import json
import shutil
import subprocess
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import author, ledger, live, simulator
from data_gen.cad import benchmark, corpus, holdout, session
from data_gen.strict import loads

from .test_edits import RULE
from .test_session import HOLE, STOCK, TASK

MISSED = {**HOLE, "shape": ["z", 16, 10, -1, 8, "$radius"]}
BUILD = {"tool": "build", "program": [STOCK, HOLE]}
SUBMIT = {"tool": "submit"}


def suite():
    task = deepcopy(TASK)
    task["private"]["edit_scopes"] = {"radius": RULE}
    calibration = {
        "schema": "data-gen/task/1",
        "public": {
            "brief": "Maintain a continuous bearing surface.",
            "parameters": {},
            "bounds": STOCK["shape"][1:],
        },
        "private": {
            "regions": [
                {
                    "id": "control_secret",
                    "expect": "material",
                    "shape": ["box", 1, 1, 1, 28, 18, 4],
                }
            ]
        },
    }
    return {
        "schema": holdout.SCHEMA,
        "budget": {"turns": 3, "repeats": 2, "timeout_seconds": 120, "cents": 0},
        "cases": [
            {
                "id": "control",
                "split": "calibration",
                "family": "flat",
                "lineage": "first",
                "task": calibration,
                "controls": [
                    {"expected": "accept", "program": [STOCK]},
                    {
                        "expected": "reject",
                        "program": [STOCK, {**HOLE, "shape": ["z", 6, 6, -1, 8, 2]}],
                    },
                ],
            },
            {
                "id": "unseen",
                "split": "heldout",
                "family": "heldout_family",
                "lineage": "second",
                "task": task,
                "hidden_values": {"radius": [3.125]},
            },
        ],
    }


class BlindEvaluation(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "evaluation"
        self.source = self.base / "external.json"
        self.script = self.base / "author.py"
        self.script.write_text("print('null')")
        self.suite = suite()
        self.result = self.root / "run/results.json"

    def freeze(self, cents=0):
        self.suite["budget"]["cents"] = cents
        self.source.write_text(json.dumps(self.suite))
        return holdout.freeze(self.source, self.root, None if cents else self.script)[
            "freeze_id"
        ]

    def test_split_leaks_solution_injection_and_budgets(self):
        calibration, held = self.suite["cases"]
        for change in (
            {"family": "flat"},
            {"lineage": "first"},
            {"program": [STOCK]},
            {"controls": []},
            {"hidden_values": {"radius": [2]}},
            {"id": "control"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                holdout.validate(
                    {**self.suite, "cases": [calibration, {**held, **change}]}
                )
        for text in (
            "Build this: [1,2]",
            "program: solution",
            "Maintain a continuous bearing surface 40.",
        ):
            modified = deepcopy(self.suite)
            modified["cases"][1]["task"]["public"]["brief"] = text
            with self.subTest(text=text), self.assertRaises(ValueError):
                holdout.validate(modified)
        for change in (
            {"repeats": True},
            {"turns": 1},
            {"timeout_seconds": 0},
            {"cents": 101},
            {"candidates": 2},
        ):
            with self.assertRaises(ValueError):
                holdout.validate(
                    {**self.suite, "budget": {**self.suite["budget"], **change}}
                )
        sibling = deepcopy(held)
        sibling.update(id="new", family="other", lineage="other", split="development")
        sibling["task"]["public"]["parameters"]["radius"] = [1, 2]
        sibling["task"]["private"]["regions"][0]["id"] = "renamed"
        self.suite["cases"].append(sibling)
        with self.assertRaisesRegex(ValueError, "sibling"):
            holdout.validate(self.suite)

    def test_tampered_script_plan_or_copied_directory_cannot_dispatch(self):
        frozen = self.freeze()
        copy = self.base / "clone"
        shutil.copytree(self.root, copy)
        with patch.object(author, "adapter") as send:
            with self.assertRaises(ValueError):
                benchmark.run(copy, frozen)
            with self.assertRaises(ValueError):
                benchmark.run(self.root, "0" * 64)
            script = self.root / "adapter.py"
            script.write_text("print('42')")
            with self.assertRaises(ValueError):
                benchmark.run(self.root, frozen)
            script.write_bytes(self.script.read_bytes())
            path = self.root / "frozen.json"
            data = loads(path.read_bytes())
            data["suite"]["budget"]["turns"] += 1
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                benchmark.run(self.root, frozen)
            send.assert_not_called()

    def test_siblings_do_not_overweight_family_score(self):
        rows, controls = benchmark._schedule(self.suite)
        passed = {
            **rows[0],
            "status": benchmark.PASS,
            "first": benchmark.PASS,
            "architecture": "a",
            "topology": "t",
            "duplicate": False,
            "review": False,
            "truncated": False,
        }
        failed = {**rows[1], "status": "timeout", "lineage": "third"}
        other = {**failed, "family": "new_family", "lineage": "fourth"}
        report = benchmark._report(
            {
                "attempts": [passed, passed, passed, failed, other],
                "controls": controls,
                "usage": None,
                "status": "complete",
                "freeze_id": "test",
            }
        )
        self.assertEqual(report["verified"]["rate"], 0.6)
        self.assertEqual(report["family_balanced_verified_rate"], 0.25)
        self.assertEqual(report["lineages"], 3)

    def test_blind_repair_duplicate_and_phase_barrier(self):
        frozen = self.freeze()
        actions = iter(
            [
                {"tool": "build", "program": [STOCK, MISSED]},
                {"tool": "edit", "steps": [HOLE]},
                SUBMIT,
                BUILD,
                SUBMIT,
            ]
        )
        requests = []

        def adapter(argv, req, timeout):
            requests.append(req)
            self.assertFalse(list(self.root.rglob("task.json")))
            self.assertEqual(ledger.restore(self.result)["status"], "authoring")
            self.assertEqual(timeout, 120)
            return next(actions)

        with (
            patch.object(author, "adapter", side_effect=adapter),
            patch.object(session, "evaluate", wraps=session.evaluate) as evaluate,
        ):
            report = benchmark.run(self.root, frozen)
        self.assertTrue(evaluate.called)
        self.assertEqual(requests[0], requests[3])
        for secret in (
            "secret_witness",
            "control_secret",
            "3.125",
            "heldout_family",
            "alternative 1",
            "rejected",
        ):
            self.assertNotIn(secret, json.dumps(requests))
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["verified"]["count"], 2)
        self.assertEqual(report["first_attempt"]["rate"], 0.5)
        self.assertEqual(report["repair_success"]["rate"], 1)
        self.assertEqual(report["duplicate_hits"]["rate"], 0.5)
        self.assertEqual(report["hidden_edit_grid"]["count"], 2)
        self.assertEqual(report["interface_preservation"]["count"], 2)
        self.assertEqual(report["architectures"], 1)
        self.assertIsNone(report["micro_usd_per_verified"])
        self.assertEqual(ledger.restore(self.result)["summary"], report)
        folder = self.root / "run/attempt-0"
        path = folder / "parameter-challenges.json"
        self.assertEqual(len(loads(path.read_bytes())), 2)
        path.write_text("[]")
        with self.assertRaisesRegex(ValueError, "challenge"):
            corpus.add(self.root / "run/index", folder)
        with self.assertRaises(FileExistsError):
            benchmark.run(self.root, frozen)

    def test_moving_but_insensitive_gauges_do_not_certify_edits(self):
        self.suite["budget"]["repeats"] = 1
        task = self.suite["cases"][1]["task"]
        task["private"]["regions"] = [
            {"id": "loose", "expect": "void", "shape": ["z", 15, 10, 0, 6, "=radius/2"]}
        ]
        frozen = self.freeze()
        with patch.object(author, "adapter", side_effect=[BUILD, SUBMIT]):
            report = benchmark.run(self.root, frozen)
        self.assertEqual(report["outcomes"], {"insensitive_gauges": 1})
        self.assertEqual(report["edit_grid"]["rate"], 0)
        self.assertEqual(report["verified"]["count"], 0)
        self.assertFalse((self.root / "run/attempt-0/model.step").exists())

    def test_interrupt_keeps_all_rows_and_consumes_the_plan(self):
        frozen = self.freeze()
        with (
            patch.object(author, "adapter", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            benchmark.run(self.root, frozen)
        report = ledger.restore(self.result)["summary"]
        self.assertEqual(report["outcomes"], {"interrupted": 1, "not_run": 1})
        self.assertEqual(report["verified"]["total"], 2)
        with self.assertRaises(FileExistsError):
            benchmark.run(self.root, frozen)

    def test_sandboxed_script_real_invalid_json_and_hidden_edit_failure(self):
        self.suite["budget"]["repeats"] = 1
        trap = {**HOLE, "shape": ["z", 15, 10, -1, 8, "=radius+(radius-2)*(radius-3)"]}
        self.script.write_text(f"""import json,sys,os
req=json.load(sys.stdin)
assert not os.path.exists({str(self.root)!r})
assert req['parameters']=={{'radius':[2,3]}}
if not req['feedback']['history']: print('not JSON')
elif not req['previous']: print(json.dumps({{"tool":"build","program":{[STOCK, trap]!r}}}))
else: print('{{"tool":"submit"}}')
""")
        frozen = self.freeze()
        self.script.unlink()
        self.source.unlink()
        report = benchmark.run(self.root, frozen)
        self.assertEqual(report["nominal"]["count"], 1)
        self.assertEqual(report["hidden_edit_grid"]["rate"], 0)
        self.assertEqual(report["outcomes"], {"rejected": 1})
        self.assertEqual(report["malformed_attempts"]["count"], 1)
        self.assertEqual(report["first_outcomes"], {"no_first_build": 1})

    def test_midpoint_and_stratified_edits_are_frozen_and_blind(self):
        self.suite["budget"]["repeats"] = 1
        case = self.suite["cases"][1]
        del case["hidden_values"]
        case["sample_edits"] = {"seed": 7163751, "axes": {"radius": 4}}
        case["task"]["private"]["billet_milling"] = {}
        frozen = self.freeze()
        plan = loads((self.root / "frozen.json").read_bytes())
        samples = plan["sampled_values"]["unseen"]["radius"]
        self.assertEqual(samples[0], 2.5)
        self.assertEqual([int((x - 2) * 3) for x in samples[1:]], [0, 1, 2])
        self.assertEqual(
            holdout.validate(self.suite)["cases"][1]["hidden_values"]["radius"], samples
        )
        case["sample_edits"]["seed"] += 1
        self.assertNotEqual(
            holdout.validate(self.suite)["cases"][1]["hidden_values"]["radius"], samples
        )
        trap = {**HOLE, "shape": ["z", 15, 10, -1, 8, "=radius+(radius-2)*(radius-3)"]}
        with patch.object(
            author,
            "adapter",
            side_effect=[{"tool": "build", "program": [STOCK, trap]}, SUBMIT],
        ) as send:
            report = benchmark.run(self.root, frozen)
        self.assertEqual(report["outcomes"], {"rejected": 1})
        self.assertEqual(report["hidden_edit_grid"]["total"], 1)
        self.assertEqual(report["milling_screen"]["total"], 1)
        for call in send.call_args_list:
            request = call.args[1]
            self.assertEqual(request["parameters"], {"radius": [2, 3]})
            self.assertNotIn("7163751", str(request))
            self.assertNotIn(str(samples[1]), str(request))
        self.assertEqual(
            loads((self.root / "run/attempt-0/check-2/case.json").read_bytes())[
                "values"
            ],
            {"radius": 2.5},
        )

    def test_no_silent_truncation_or_automatic_sampling_of_discrete_axes(self):
        case = self.suite["cases"][1]
        case["sample_edits"] = {"seed": 42, "axes": {"radius": 2}}
        with self.assertRaises(ValueError):
            holdout.validate(self.suite)
        del case["hidden_values"]
        for invalid in (
            {"seed": True},
            {"axes": {}},
            {"axes": {"radius": 7}},
            {"axes": {"radius": True}},
            {"axes": {"wrong": 1}},
        ):
            case["sample_edits"] = {"seed": 1, "axes": {"radius": 2}, **invalid}
            with self.subTest(rule=invalid), self.assertRaises(ValueError):
                holdout.validate(self.suite)
        case["task"]["public"]["parameters"].update(center=[15, 16], depth=[1, 2])
        case["sample_edits"] = {
            "seed": 42,
            "axes": {"radius": 6, "center": 6, "depth": 1},
        }
        with self.assertRaisesRegex(ValueError, "too many assignments"):
            holdout.validate(self.suite)

    def test_failures_and_bad_controls_are_not_silently_dropped(self):
        for item in self.suite["cases"][0]["controls"]:
            item["expected"] = "reject" if item["expected"] == "accept" else "accept"
        frozen = self.freeze()
        with patch.object(
            author,
            "adapter",
            side_effect=[subprocess.TimeoutExpired("author", 1), {}, {}, {}],
        ):
            report = benchmark.run(self.root, frozen)
        self.assertEqual(report["outcomes"], {"timeout": 1, "malformed": 1})
        self.assertEqual(report["verified"], {"count": 0, "total": 2, "rate": 0})
        self.assertEqual(report["status"], "calibration_failed")
        self.assertEqual(report["false_accept"]["rate"], 1)
        self.assertEqual(report["false_reject"]["rate"], 1)

    def test_mocked_transport_cost_and_authorization(self):
        frozen = self.freeze(50)
        wires = []

        def reply(wire, identity, trace):
            wires.append(wire)
            body = loads(wire)
            self.assertEqual(identity, body["metadata"]["data_gen_request"])
            data = simulator.render(
                {
                    "role": "author",
                    "body": body,
                    "id": body["metadata"]["data_gen_request"],
                    "max_output_tokens": live.MAXIMUM,
                },
                {"program": []},
            )
            data["model"] = live.MODEL
            action = BUILD if len(wires) == 1 else SUBMIT
            data["output"][0]["content"][0]["text"] = json.dumps(action)
            return data

        with patch.object(live, "post", side_effect=reply):
            for cents, consent in ((0, False), (50, False), (51, True)):
                with self.assertRaises(ValueError):
                    benchmark.run(self.root, frozen, cents, consent)
            self.assertFalse(wires)
            report = benchmark.run(self.root, frozen, 50, True)
        self.assertEqual(len(wires), 5)
        self.assertNotIn(b"secret_witness", b"".join(wires))
        self.assertNotIn(b"3.125", b"".join(wires))
        self.assertEqual(report["verified"]["rate"], 0.5)
        self.assertGreater(report["micro_usd_per_verified"], 0)
        self.assertEqual(
            report["micro_usd_per_verified"], report["conservative_usage"]["micro_usd"]
        )

    def test_uncertain_charge_aborts_but_keeps_unstarted_slots(self):
        frozen = self.freeze(50)
        with patch.object(live, "post", side_effect=TimeoutError) as send:
            report = benchmark.run(self.root, frozen, 50, True)
        send.assert_called_once()
        self.assertEqual(report["status"], "halted")
        self.assertEqual(report["outcomes"], {"timeout": 1, "not_run": 1})
        self.assertEqual(report["first_attempt"]["total"], 2)
        self.assertEqual(report["conservative_usage"]["unknown"], 1)
        self.assertIsNone(report["micro_usd_per_verified"])
