import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger, live
from data_gen.cad import astra
from data_gen.strict import loads
from ops import astra_pilot as pilot


def response(body):
    return {
        "object": "response",
        "id": "resp_42",
        "model": astra.MODEL,
        "metadata": body["metadata"],
        "status": "completed",
        "service_tier": "default",
        "tools": [],
        "usage": {
            "input_tokens": 1100,
            "output_tokens": 100,
            "total_tokens": 1200,
            "input_tokens_details": {
                "cached_tokens": 0,
                "cache_write_tokens": 100,
                "cache_write_tokens_details": {
                    "ttl_30m_tokens": 100,
                    "ttl_12h_tokens": 0,
                },
            },
            "output_tokens_details": {"reasoning_tokens": 50},
        },
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps({"verdict": "no_issue_observed"}),
                    }
                ],
            }
        ],
    }


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.root = Path(self.temp) / "run"
        self.body = {
            "model": astra.MODEL,
            "max_output_tokens": 1024,
            "tools": [],
            "store": False,
            "stream": False,
            "service_tier": "default",
            "truncation": "disabled",
            "reasoning": {"effort": "low"},
            "metadata": {"data_gen_request": "a" * 64},
            "input": [{"content": []}],
        }
        self.job = ("gear", 0, {}, self.body)
        self.post = self.enterContext(patch.object(live, "post"))
        self.count = self.enterContext(patch.object(pilot, "count", return_value=1100))

    def test_consent_and_frozen_inputs(self):
        for consent, cents in [(False, 200), (True, 201), (True, 0)]:
            with self.assertRaises(ValueError):
                pilot.run(Path(self.temp), self.root, consent=consent, cents=cents)
        source = Path(self.temp) / "source"
        source.mkdir()
        (source / "brief.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "manifest"):
            pilot.run(source, self.root, consent=True, cents=200)
        self.count.assert_not_called()
        self.post.assert_not_called()

    def test_transport_is_separate_from_frozen_packet(self):
        wire = astra.transport_body(self.body)
        self.assertEqual(self.body["input"][0]["content"], [])
        self.assertIn("JSON", wire["input"][0]["content"][-1]["text"])
        self.assertEqual(wire["metadata"], self.body["metadata"])

    def test_count_and_reservation_precede_dispatch(self):
        with ledger.session(self.root, {"limits": pilot.LIMITS}) as book:
            self.count.return_value = 2049
            with self.assertRaises(ledger.Halt):
                pilot.dispatch(book, self.job)
            self.post.assert_not_called()
            self.count.return_value = 1100

            def transport(wire, identity, trace):
                self.assertEqual(
                    ledger.restore(book.path)["calls"][0]["micro_usd"], 102400
                )
                self.assertEqual(identity, loads(wire)["metadata"]["data_gen_request"])
                return response(self.body)

            self.post.side_effect = transport
            with patch.object(
                pilot.mechanical_vision, "response_label", return_value="keep"
            ):
                pilot.dispatch(book, self.job)
            self.assertEqual(
                book.usage(),
                {"calls": 1, "unknown": 0, "tokens": 1200, "micro_usd": 32500},
            )
            with self.assertRaises(ledger.Halt):
                pilot.dispatch(book, self.job)
            self.post.assert_called_once()

    def test_timeout_and_malformed_usage_never_retry(self):
        bad = response(self.body)
        bad["usage"]["total_tokens"] += 1
        for i, answer in enumerate([TimeoutError(), bad]):
            self.post.side_effect = [answer]
            with ledger.session(
                Path(self.temp) / str(i), {"limits": pilot.LIMITS}
            ) as book:
                for _ in range(2):
                    with self.assertRaises(ledger.Halt):
                        pilot.dispatch(book, self.job)
                self.assertEqual(book.usage()["unknown"], 1)
                self.assertEqual(book.usage()["micro_usd"], 102400)
        self.assertEqual(self.post.call_count, 2)

    def test_invalid_verdict_does_not_erase_measured_usage(self):
        with ledger.session(self.root, {"limits": pilot.LIMITS}) as book:
            self.post.return_value = response(self.body)
            with self.assertRaises(ledger.Halt):
                pilot.dispatch(book, self.job)
            (entry,) = ledger.restore(book.path)["calls"]
            self.assertEqual(entry["state"], "settled")
            self.assertEqual(entry["trace"]["failure"], "invalid_output")
            self.assertNotIn("label", entry)
            self.assertEqual(book.usage()["unknown"], 0)

    def test_extended_output_is_author_only_and_fully_reserved(self):
        wire = {**self.body, "max_output_tokens": 2048}
        limits = {**pilot.LIMITS, "max_output": 2048}
        with ledger.session(self.root, {"limits": limits}) as book:
            for body, stage in ((wire, "reviewer"), (self.body, "author")):
                with self.assertRaises(ledger.Halt):
                    pilot.metered(book, "mount", 0, body, stage)
            self.count.assert_not_called()

            def transport(*_):
                self.assertEqual(
                    ledger.restore(book.path)["calls"][0]["micro_usd"], 153600
                )
                reply = response(wire)
                reply["usage"].update(output_tokens=1800, total_tokens=2900)
                return reply

            self.post.side_effect = transport
            _, entry = pilot.metered(book, "mount", 0, wire, "author")
            pilot._verify_call(entry, wire, ["mount", 0], "author")
            self.assertEqual(book.usage()["micro_usd"], 117500)

    def test_cache_writes_and_receipt_binding(self):
        answer = response(self.body)
        self.assertEqual(pilot.receipt(answer, self.body)["writes"], 100)
        for change in (
            {"cache_write_tokens": True},
            {"cache_write_tokens": 1101},
            {"cache_write_tokens_details": {"ttl_30m_tokens": 99}},
            {"cache_write_tokens_details": {"other": 100}},
            {"cached_tokens": 1001},
        ):
            reply = response(self.body)
            reply["usage"]["input_tokens_details"].update(change)
            with self.assertRaises(ledger.Halt):
                pilot.receipt(reply, self.body)
        with self.assertRaises(ledger.Halt):
            pilot.receipt(answer, {"metadata": {"data_gen_request": "unrelated"}})

    def test_architecture_limit_is_reserved_before_output(self):
        wire = {**self.body, "max_output_tokens": 4096}
        limits = {**pilot.LIMITS, "max_output": 4096, "micro_usd": 256000}
        with ledger.session(self.root, {"limits": limits}) as book:
            with self.assertRaises(ledger.Halt):
                pilot.metered(book, "layout", 0, wire, "reviewer")
            self.count.assert_not_called()
            self.post.side_effect = TimeoutError()
            with self.assertRaises(ledger.Halt):
                pilot.metered(book, "layout", 0, wire, "author")
            self.assertEqual(book.usage()["micro_usd"], 256000)
            self.assertEqual(book.usage()["unknown"], 1)
            self.post.assert_called_once()

    def test_finish_never_reruns_canary_or_completed_calls(self):
        jobs = [
            self.job,
            ("gear", 1, {}, {**self.body, "metadata": {"data_gen_request": "b" * 64}}),
        ]

        def transport(wire, identity, trace):
            reply = response(loads(wire))
            reply["id"] = "resp_" + identity
            return reply

        self.post.side_effect = transport
        with (
            patch.object(pilot, "prepare", return_value=({}, jobs)),
            patch.object(
                pilot.mechanical_vision, "response_label", return_value="keep"
            ),
        ):

            def start(finish):
                pilot.run(
                    Path(self.temp) / "public",
                    self.root,
                    consent=True,
                    cents=200,
                    finish=finish,
                )

            start(False)
            self.assertEqual(self.post.call_count, 1)
            start(True)
            with self.assertRaises(ledger.Halt):
                start(True)
            with self.assertRaises(FileExistsError):
                start(False)
            self.assertEqual(self.post.call_count, 2)
