import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from forge.ledger import Halt, session
from forge.strict import loads
from forge.studio import pilot


class Accounting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "run"
        self.plan = {
            "limits": {
                "calls": 2,
                "tokens": 24,
                "max_output": 10,
                "micro_usd": 44,
                "input_rate": 1,
                "output_rate": 2,
            }
        }

    def test_reserve_before_send_and_stop_at_all_three_limits(self):
        for k, v in [("tokens", 11), ("micro_usd", 21), ("calls", 1)]:
            plan = {"limits": {**self.plan["limits"], k: v}}
            send = Mock(return_value=([], 2))
            with session(self.root / k, plan) as ledger:
                if k == "calls":
                    ledger.dispatch("author", send, {})
                    send.reset_mock()
                with self.assertRaisesRegex(Halt, "budget"):
                    ledger.dispatch("author", send, {})
                send.assert_not_called()

    def test_uncertain_debit_never_refunded(self):
        def interrupt(request, limit):
            record = loads((self.root / "ledger.json").read_bytes())["calls"][0]
            self.assertEqual(record["state"], "reserved")
            self.assertEqual(record["micro_usd"], 22)
            raise KeyboardInterrupt

        with (
            self.assertRaises(KeyboardInterrupt),
            session(self.root, self.plan) as ledger,
        ):
            ledger.dispatch("author", interrupt, {})
        with (
            session(self.root, self.plan, resume=True) as ledger,
            self.assertRaisesRegex(Halt, "uncertain"),
        ):
            ledger.dispatch("author", self.fail, {})
        with session(self.root, self.plan, resume=True, retry_unknown=True) as ledger:
            ledger.dispatch("author", lambda req, cap: ([], 2), {})
            self.assertEqual(
                ledger.usage(),
                {"calls": 2, "tokens": 16, "micro_usd": 28, "unknown": 1},
            )
            with self.assertRaises(Halt):
                ledger.dispatch("challenger", self.fail, {})

    def test_exclusive_resume_and_changed_plan(self):
        with session(self.root, self.plan) as ledger:
            ledger.dispatch("author", lambda req, cap: ([], 2), {})
            with (
                self.assertRaises(BlockingIOError),
                session(self.root, self.plan, resume=True),
            ):
                self.fail()
        with (
            self.assertRaisesRegex(Halt, "changed plan"),
            session(self.root, {**self.plan, "extra": 1}, resume=True),
        ):
            self.fail()
        with (
            session(self.root, self.plan, resume=True) as ledger,
            self.assertRaisesRegex(Halt, "diverged"),
        ):
            ledger.dispatch("author", self.fail, {"changed": True})

    def test_invalid_usage_does_not_release_reservation(self):
        with self.assertRaises(Halt), session(self.root, self.plan) as ledger:
            ledger.dispatch("author", lambda req, cap: ([], True), {})
        with session(self.root, self.plan, resume=True) as ledger:
            self.assertEqual(ledger.usage()["micro_usd"], 22)

    def test_damaged_accounting_is_not_a_fresh_budget(self):
        import json

        with session(self.root, self.plan) as ledger:
            ledger.dispatch("author", lambda req, cap: ([], 2), {})
        path = self.root / "ledger.json"
        state = loads(path.read_bytes())
        state["calls"].clear()
        path.write_text(json.dumps(state))
        with (
            self.assertRaisesRegex(Halt, "damaged"),
            session(self.root, self.plan, resume=True),
        ):
            self.fail()

    def test_scripted_recovery_after_kernel_interruption(self):
        fixture = self.root.parent / "adapters"
        script = Path(__file__).parent / "examples" / "studio_replay.py"
        subprocess.run(
            [sys.executable, "-B", str(script), "setup", str(fixture)],
            check=True,
            timeout=10,
        )
        config = loads((fixture / "config.json").read_bytes())
        brief = loads((fixture / "brief.json").read_bytes())
        with (
            patch("forge.author.attempt", return_value={"error": {"stage": "worker"}}),
            self.assertRaisesRegex(Halt, "worker"),
        ):
            pilot(brief, self.root, config, workers=3)
        from forge.studio import send

        with patch("forge.studio.send", wraps=send) as calls:
            report = pilot(brief, self.root, config, workers=3, resume=True)
            self.assertEqual(report["status"], "qualified")
            self.assertEqual(report["offline_usage"]["calls"], 4)
            self.assertEqual(report["execution"], "execution-0001")
            self.assertEqual(
                pilot(brief, self.root, config, workers=3, resume=True), report
            )
            self.assertEqual(calls.call_count, 2)
            (self.root / report["execution"] / "frozen.json").unlink()
            with self.assertRaisesRegex(Halt, "evidence changed"):
                pilot(brief, self.root, config, workers=3, resume=True)
