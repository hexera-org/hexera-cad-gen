import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger, live
from data_gen.strict import loads

from .test_session import HOLE, STOCK, TASK


class LiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "run"
        self.http = self.enterContext(patch.object(live, "HTTPSConnection"))
        self.enterContext(
            patch.object(live, "credential", return_value="test-credential")
        )

    def test_real_kernel_mock_transport(self):
        self._exercise(False)

    def test_real_kernel_mock_image_transport(self):
        self._exercise(True)

    def test_goal_uses_one_ledger_without_sending_hidden_checks(self):
        self._exercise(False, from_goal=True)
        calls = ledger.restore(self.root / "ledger.json")["calls"]
        self.assertEqual(
            [row["stage"] for row in calls], ["brief", "checks", "author", "author"]
        )
        self.assertEqual(len(calls), 4)

    def test_competing_designs_share_one_spending_cap(self):
        self._exercise(False, from_goal=True, candidates=2)
        report = loads((self.root / "design/competition.json").read_bytes())
        self.assertEqual(report["turns"], 6)
        self.assertEqual(report["review_shortlist"], [0])
        self.assertEqual(report["passed_candidates"], 2)

    def test_coverage_hint_only_reaches_the_brief_request(self):
        from data_gen.cad.corpus import direction

        self._exercise(False, from_goal=True, focus=(2, 0))
        bodies = [
            loads(call.args[2])
            for call in self.http.return_value.request.call_args_list
        ]
        self.assertIn(direction((2, 0)), bodies[0]["instructions"])
        self.assertTrue(
            all(direction((2, 0)) not in body["instructions"] for body in bodies[1:])
        )
        self.assertNotIn("exploration_cell", json.dumps(bodies))

    def test_billet_goal_freezes_private_tool_without_additional_calls(self):
        self._exercise(False, from_goal=True, billet_milling=True)
        bodies = [
            loads(call.args[2])
            for call in self.http.return_value.request.call_args_list
        ]
        self.assertEqual(len(bodies), 4)
        self.assertIn("solid billet", bodies[0]["instructions"])
        self.assertIn("billet_milling", bodies[1]["instructions"])
        self.assertNotIn("private_access", json.dumps(bodies))
        self.assertIn("solid billet", loads(bodies[2]["input"])["brief"])
        row = loads((self.root / "design/check-1/report.json").read_bytes())
        self.assertIn("private_access", row["checks"]["billet_milling"]["targets"])

    def _exercise(
        self, images, *, from_goal=False, candidates=1, focus=None, billet_milling=False
    ):
        conn = self.http.return_value
        reply = conn.getresponse.return_value
        reply.status = 200

        def read(_):
            method, path, wire, headers = conn.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/responses"))
            self.assertEqual(headers["Authorization"], "Bearer test-credential")
            body = loads(wire)
            self.assertEqual(
                headers["X-Client-Request-Id"], body["metadata"]["data_gen_request"]
            )
            self.assertFalse(body["store"] or body["tools"])
            self.assertNotIn(b"secret_witness", wire)
            self.assertNotIn(b"test-credential", wire)
            self.assertEqual(
                ledger.restore(self.root / "ledger.json")["calls"][-1]["state"],
                "reserved",
            )
            self.assertNotIn(b'"mask"', wire)
            turn = conn.request.call_count - (2 if from_goal else 0)
            if turn < 1:
                data = loads(body["input"])
                self.assertNotIn("submit", body["instructions"])
                if turn == -1:
                    self.assertEqual(data, {"brief": "Invent a fixture"})
                    action = TASK["public"]
                else:
                    self.assertEqual(set(data), {"brief", "parameters", "spec"})
                    self.assertEqual(data["spec"], {"bounds": TASK["public"]["bounds"]})
                    action = TASK["private"]
                    if billet_milling:
                        from .test_milling import TOOL

                        action = {
                            **action,
                            "billet_milling": {
                                "access": [{**TOOL, "id": "private_access"}]
                            },
                        }
            elif turn % 2 == 1:
                self.assertFalse(loads(body["input"])["previous"])
                action = {
                    "tool": "build",
                    "program": [STOCK, HOLE],
                    "sections": {"z": 3},
                }
            else:
                content = body["input"]
                if images:
                    text, image = content[0]["content"]
                    self.assertTrue(
                        image["image_url"].startswith("data:image/png;base64,")
                    )
                    content = text["text"]
                else:
                    self.assertNotIn(b"input_image", wire)
                self.assertNotIn("mask", loads(content)["feedback"]["sections"]["z"])
                action = {"tool": "submit"}
            return json.dumps(
                {
                    "object": "response",
                    "id": f"resp_{conn.request.call_count}",
                    "status": "completed",
                    "model": live.MODEL,
                    "metadata": body["metadata"],
                    "service_tier": "default",
                    "tools": [],
                    "usage": {
                        "input_tokens": 1500,
                        "output_tokens": 200,
                        "total_tokens": 1700,
                        "input_tokens_details": {"cached_tokens": 0},
                        "output_tokens_details": {"reasoning_tokens": 20},
                    },
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {"type": "output_text", "text": json.dumps(action)}
                            ],
                        }
                    ],
                }
            ).encode()

        reply.read.side_effect = read
        calls = 2 * candidates + 2 * int(from_goal)
        result = live.pilot(
            "Invent a fixture" if from_goal else TASK,
            self.root,
            max(4, calls),
            50,
            True,
            send_sections=images,
            from_goal=from_goal,
            candidates=candidates,
            focus=focus,
            billet_milling=billet_milling,
        )
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(
            result["conservative_usage"],
            {
                "calls": calls,
                "tokens": 1700 * calls,
                "micro_usd": 2500 * calls,
                "unknown": 0,
            },
        )
        self.assertNotIn("test-credential", (self.root / "ledger.json").read_text())

    def test_no_consent_or_budget(self):
        with self.assertRaises(ValueError):
            live.pilot(TASK, self.root, 4, 50, True, focus=(1, 0))
        with self.assertRaises(ValueError):
            live.pilot(
                "new", self.root, 4, 50, True, focus=(1, "prompt"), from_goal=True
            )
        with self.assertRaises(ValueError):
            live.pilot(
                "New component", self.root, 5, 50, True, from_goal=True, candidates=2
            )
        with self.assertRaises(ValueError):
            live.pilot(json.dumps(TASK), self.root, 6, 50, True, from_goal=True)
        self.http.assert_not_called()
        with self.assertRaises(ValueError):
            live.pilot("New component", self.root, 3, 50, True, from_goal=True)
        with self.assertRaises(ValueError):
            live.pilot("New component", self.root, 6, 50, False, from_goal=True)
        with self.assertRaises(ValueError):
            live.pilot(TASK, self.root, 4, 50, False)
        result = live.pilot(TASK, self.root, 4, 1, True)
        self.assertEqual(result["conservative_usage"]["calls"], 0)
        self.http.assert_not_called()

    def test_uncertain_debit_stops(self):
        conn = self.http.return_value
        conn.getresponse.side_effect = TimeoutError()
        result = live.pilot(TASK, self.root, 6, 50, True)
        self.assertEqual(result["status"], "adapter_error")
        self.assertEqual(result["conservative_usage"]["unknown"], 1)
        conn.request.assert_called_once()
        entry = ledger.restore(self.root / "ledger.json")["calls"][0]
        self.assertEqual(entry["trace"], {"failure": "timeout"})
        self.assertEqual(
            entry["request"], conn.request.call_args.args[3]["X-Client-Request-Id"]
        )
        self.assertGreater(entry["started_at"], 0)
        with self.assertRaises(FileExistsError):
            live.pilot(TASK, self.root, 6, 50, True)

    def test_transport_diagnostics_are_bounded_and_private(self):
        conn = self.http.return_value
        reply = conn.getresponse.return_value
        for status, raw, failure in (
            (429, b"test-credential", "http_error"),
            (200, b"test-credential", "invalid_json"),
            (200, b"x" * 1048577, "oversized_response"),
            (200, b"{}", "missing_usage"),
            (
                200,
                b'{"usage":{"input_tokens":3},"model":"test-credential"}',
                "receipt_model",
            ),
        ):
            with self.subTest(failure=failure):
                conn.reset_mock()
                reply.status = status
                reply.getheader.return_value = "test-credential"
                reply.read.return_value = raw
                root = self.root / failure
                result = live.pilot(TASK, root, 6, 50, True)
                self.assertEqual(result["status"], "adapter_error")
                conn.request.assert_called_once()
                if status != 200:
                    reply.read.assert_not_called()
                path = root / "ledger.json"
                self.assertNotIn("test-credential", path.read_text())
                (entry,) = ledger.restore(path)["calls"]
                self.assertEqual(
                    entry["trace"], {"failure": failure, "http_status": status}
                )
                self.assertEqual(entry["state"], "reserved")
                self.assertEqual(entry["micro_usd"], 420480)

    def test_receipt_validation_precedes_output_failure(self):
        from data_gen import simulator

        conn = self.http.return_value
        reply = conn.getresponse.return_value
        reply.status = 200
        rid = "req_" + "a" * 32
        reply.getheader.return_value = rid

        def read(_):
            wire = loads(conn.request.call_args.args[2])
            data = simulator.render(
                {
                    "body": wire,
                    "id": wire["metadata"]["data_gen_request"],
                    "role": "author",
                    "max_output_tokens": live.MAXIMUM,
                },
                {"program": []},
            )
            data["model"] = live.MODEL
            data["output"][0]["content"][0]["text"] = "bad-output-secret"
            if failure == "receipt_schema":
                data["usage"]["total_tokens"] += 1
            return json.dumps(data).encode()

        reply.read.side_effect = read
        for failure in ("receipt_schema", "invalid_output"):
            conn.reset_mock()
            root = self.root / failure
            result = live.pilot(TASK, root, 6, 50, True)
            conn.request.assert_called_once()
            path = root / "ledger.json"
            self.assertNotIn("bad-output-secret", path.read_text())
            (entry,) = ledger.restore(path)["calls"]
            self.assertEqual(
                entry["trace"],
                {"failure": failure, "http_status": 200, "http_request_id": rid},
            )
            settled = failure == "invalid_output"
            self.assertEqual(entry["state"], "settled" if settled else "reserved")
            self.assertEqual(result["conservative_usage"]["unknown"], int(not settled))
