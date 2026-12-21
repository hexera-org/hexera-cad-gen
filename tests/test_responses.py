import json
import shutil
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from data_gen import broker, responses, simulator
from data_gen.isolation import ROOT
from data_gen.ledger import Halt, checkpoint, restore
from data_gen.rehearse import exchange, provision
from data_gen.strict import key, loads

from .test_session import HOLE, STOCK, TASK


class ResponsesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.account = self.root / "account"
        self.limits = loads((ROOT / "examples/account.json").read_bytes())
        self.policy = provision(self.account, self.limits, wire=True)
        self.example = {"program": [STOCK, HOLE]}
        self.fixture = self.root / "author.json"
        script = {"program": self.example["program"]}
        self.fixture.write_text(json.dumps(script))
        self.msg = {
            "op": "call",
            "role": "author",
            "account": self.policy["account"],
            "plan": "p",
            "run": "r",
            "position": 1,
            "limits": self.limits,
            "request": {
                "instructions": "Return ONLY a JSON array of steps",
                "brief": "data-only",
            },
            "fixture": key(script),
        }

    def test_schema_round_trips_and_separation(self):
        for role in broker.ROLES:
            body = responses.request_body(role, self.msg["request"], "sim", 1024, "id")
            self.assertNotIn("data-only", body["instructions"])
            self.assertIn("data-only", body["input"])
            self.assertFalse(body["store"] or body["stream"] or body["tools"])
            self.assertEqual(body["service_tier"], "default")
            self.assertTrue(body["text"]["format"]["strict"])
            regions = TASK["private"]["regions"]
            value = {
                "requirements": {
                    "spec": {
                        "bounds": TASK["public"]["bounds"],
                        "regions": regions,
                        "parameter_regions": [{**regions[0], "id": "parameter_probe"}],
                        "topology": {"handles": 1, "cavities": 0},
                    },
                    "interfaces": ["body"],
                },
                "author": self.example["program"],
                "challenger": [
                    {
                        "id": f"fault_{i}",
                        "kind": "mutant",
                        "step": "bore",
                        "replace": ["z", 15, 10, 0, 6, i],
                        "target": "region:keep",
                    }
                    for i in (1, 2, 3)
                ],
            }[role]
            self.assertTrue(
                responses.conforms(responses.wrap(role, value), responses.schema(role)),
                role,
            )

    def test_copied_account_is_not_authoritative(self):
        other = self.root / "clone"
        shutil.copytree(self.account, other)
        with self.assertRaisesRegex(Halt, "storage identity"):
            exchange(other, self.msg, self.fixture)

    def test_wire_failures_after_debit_are_never_retried(self):
        original = simulator.dispatch
        for i, fault in enumerate(
            (
                301,
                401,
                408,
                409,
                429,
                500,
                503,
                "truncated",
                "wrong_id",
                "duplicate",
                "timeout",
            )
        ):
            account = self.root / f"fault{i}"
            policy = provision(account, self.limits, wire=True)
            msg = {**self.msg, "account": policy["account"]}

            def interrupted(*args, mode=fault):
                status, headers, body = original(*args)
                if mode == "timeout":
                    raise TimeoutError
                if mode == "truncated":
                    body = body[:-2]
                elif mode == "wrong_id":
                    headers["x-request-id"] = "other"
                elif mode == "duplicate":
                    body = b'{"id":"a","id":"b"}'
                else:
                    status = mode
                return status, headers, body

            with (
                self.subTest(fault=fault),
                patch.object(simulator, "dispatch", side_effect=interrupted) as sender,
            ):
                with self.assertRaises((Halt, TimeoutError)):
                    broker.transact(account / "account", msg, self.fixture)
                with self.assertRaisesRegex(Halt, "reservation"):
                    broker.transact(account / "account", msg, self.fixture)
                bill = broker.transact(account / "account", {"op": "reconcile"})
                self.assertEqual((bill["calls"], bill["unknown"]), (1, 0))
                self.assertIsInstance(
                    broker.transact(account / "account", msg, self.fixture), list
                )
                sender.assert_called_once()

    def test_underreported_visible_tokens_freeze_dispatch(self):
        original = simulator.complete

        def underreport(envelope, credential, storage, fixture):
            result = original(envelope, credential, storage, fixture)
            usage = result["usage"]
            usage.update(output_tokens=0, total_tokens=usage["input_tokens"])
            checkpoint(
                storage / (envelope["id"] + ".json"),
                simulator.billing_record(result, envelope),
            )
            return result

        with (
            patch.object(simulator, "complete", side_effect=underreport),
            self.assertRaisesRegex(Halt, "visible output"),
        ):
            broker.transact(self.account / "account", self.msg, self.fixture)
        with self.assertRaisesRegex(Halt, "visible output"):
            exchange(self.account, {"op": "reconcile"})
        with self.assertRaisesRegex(Halt, "reservation"):
            exchange(self.account, {**self.msg, "run": "other"}, self.fixture)
        status = exchange(self.account, {"op": "status"})["usage"]
        self.assertEqual((status["calls"], status["unknown"]), (1, 1))
        self.assertGreater(status["tokens"], self.limits["max_output"])

    def test_invalid_state_cannot_be_silently_reconciled(self):
        exchange(self.account, self.msg, self.fixture)
        path = self.account / "account/book.json"
        book = restore(path)
        book["calls"][0]["state"] = "cancelled"
        checkpoint(path, book)
        with self.assertRaisesRegex(Halt, "invalid call state"):
            exchange(self.account, {"op": "reconcile"})

    def test_unusable_completion_billed_once(self):
        original = simulator.complete

        def interrupted(envelope, credential, storage, fixture):
            result = original(envelope, credential, storage, fixture)
            result.update(
                status="incomplete",
                output=[],
                incomplete_details={"reason": "max_output_tokens"},
            )
            counts = result["usage"]
            counts["output_tokens_details"]["reasoning_tokens"] = counts[
                "output_tokens"
            ]
            counts["input_tokens_details"]["cached_tokens"] = 5
            checkpoint(
                storage / (envelope["id"] + ".json"),
                simulator.billing_record(result, envelope),
            )
            return result

        with (
            patch.object(simulator, "complete", side_effect=interrupted),
            self.assertRaisesRegex(Halt, "unsuccessful"),
        ):
            broker.transact(self.account / "account", self.msg, self.fixture)
        with self.assertRaisesRegex(Halt, "unsuccessful"):
            exchange(self.account, self.msg, self.fixture)
        (entry,) = restore(self.account / "account/book.json")["calls"]
        self.assertEqual(entry["reasoning"], entry["output"])
        self.assertEqual(entry["micro_usd"], entry["input"] + entry["output"] * 2)
        self.assertEqual(entry["cached"], 5)
        self.assertEqual(entry["state"], "settled")

    def test_no_refusals_partial_json_or_tool_calls(self):
        self.msg["request"]["feedback"] = {"status": "fail"}
        exchange(self.account, self.msg, self.fixture)
        record = restore(next((self.account / "account/provider").glob("*.json")))
        self.assertNotIn("output", record)
        identity = record["id"]
        envelope = {
            "id": identity,
            "role": "author",
            "max_output_tokens": self.limits["max_output"],
            "body": responses.request_body(
                "author",
                self.msg["request"],
                simulator.MODEL,
                self.limits["max_output"],
                identity,
            ),
        }
        receipt = simulator.render(envelope, loads(self.fixture.read_bytes()))
        self.assertEqual(record, simulator.billing_record(receipt, envelope))
        role = "author"
        output = receipt["output"][0]
        good = deepcopy(receipt)
        good["output"].insert(0, {"type": "reasoning", "summary": []})
        self.assertEqual(responses.answer(good, role), self.example["program"])
        for bad in (
            [],
            [output, output],
            [{"type": "function_call"}, output],
            [{**output, "role": "user"}],
            [{**output, "status": "incomplete"}],
            [{**output, "content": [{"type": "refusal", "refusal": "no"}]}],
            [
                {
                    **output,
                    "content": [{"type": "output_text", "text": '{"program":[]}'}],
                }
            ],
            [{**output, "content": [{"type": "output_text", "text": '{"program":'}]}],
        ):
            with self.assertRaises(Halt):
                responses.answer({**receipt, "output": bad}, role)
        counts = receipt["usage"]
        for updates in (
            {"model": "other"},
            {"service_tier": "priority"},
            {"tools": [{"type": "web_search"}]},
            {"output": [{"type": "web_search_call"}]},
            {"usage": {**counts, "unknown_tokens": 1}},
            {
                "usage": {
                    **counts,
                    "input_tokens_details": {
                        "cached_tokens": 0,
                        "cache_write_tokens": 1,
                    },
                }
            },
            {"metadata": {}},
            {"usage": None},
            {"usage": {**counts, "output_tokens": True}},
            {
                "usage": {
                    **counts,
                    "output_tokens_details": {"reasoning_tokens": 999999},
                }
            },
        ):
            with self.assertRaises(Halt):
                responses.usage(
                    {**receipt, **updates},
                    identity=receipt["metadata"]["data_gen_request"],
                    model=simulator.MODEL,
                    incoming=counts["input_tokens"],
                    maximum=8192,
                )
