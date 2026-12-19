import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from forge import broker, simulator
from forge.isolation import ROOT
from forge.ledger import Halt, checkpoint, restore
from forge.rehearse import exchange, provision, rehearse
from forge.strict import key, loads


class BrokerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.account = self.root / "private"
        self.storage = self.account / "account"
        self.limits = loads((ROOT / "examples/account.json").read_bytes())
        self.fixture = self.root / "fixture.json"
        self.fixture.write_text('{"edits":[1]}')

    def start(self, **caps):
        policy = provision(self.account, {**self.limits, **caps})
        return {
            "op": "call",
            "role": "challenger",
            "account": policy["account"],
            "request": {},
            "plan": "test",
            "run": "one",
            "position": 1,
            "limits": self.limits,
            "fixture": key({"edits": [1]}),
        }

    def status(self):
        return exchange(self.account, {"op": "status"})["usage"]

    def test_concurrent_runs_share_last_call(self):
        msg = self.start(calls=1)

        def race(i):
            try:
                return exchange(self.account, {**msg, "run": str(i)}, self.fixture)
            except Halt as exc:
                self.assertIn("budget", str(exc))
                return None

        with ThreadPoolExecutor(5) as pool:
            results = list(pool.map(race, range(5)))
        self.assertEqual(results.count([1]), 1)
        self.assertEqual(
            self.status(), {"calls": 1, "tokens": 5, "micro_usd": 8, "unknown": 0}
        )

    def test_idempotent_race_and_conflicting_replay(self):
        msg = self.start()
        with ThreadPoolExecutor(4) as pool:
            results = list(
                pool.map(lambda _: exchange(self.account, msg, self.fixture), range(4))
            )
        self.assertEqual(results, [[1]] * 4)
        for changes in (
            {"request": {"changed": True}},
            {"position": 3},
            {"account": "oops"},
            {"plan": "different"},
            {"limits": {**self.limits, "input_rate": 9}},
            {"position": 2, "limits": {**self.limits, "calls": 99}},
        ):
            with self.subTest(changes=changes), self.assertRaises(Halt):
                exchange(self.account, {**msg, **changes}, self.fixture)
        self.assertEqual(self.status()["calls"], 1)

    def test_per_run_cap_and_aggregate_worst_case(self):
        msg = self.start(micro_usd=16386)
        msg["limits"] = {**self.limits, "calls": 1}
        exchange(self.account, msg, self.fixture)
        for changes in ({"position": 2}, {"run": "two"}):
            with self.assertRaisesRegex(Halt, "budget"):
                exchange(self.account, {**msg, **changes}, self.fixture)
        self.assertEqual(self.status()["calls"], 1)

    def test_lost_acknowledgement_recovers_without_retry(self):
        msg = self.start()
        original = simulator.complete

        def lose_ack(*args):
            original(*args)
            raise TimeoutError

        with (
            patch.object(simulator, "complete", side_effect=lose_ack),
            self.assertRaises(TimeoutError),
        ):
            broker.transact(self.storage, msg, self.fixture)
        self.assertEqual(
            self.status(),
            {"calls": 1, "unknown": 1, "tokens": 8194, "micro_usd": 16386},
        )
        with self.assertRaisesRegex(Halt, "reservation"):
            exchange(self.account, {**msg, "run": "second"}, self.fixture)
        bill = exchange(self.account, {"op": "reconcile"})
        self.assertEqual(bill["unknown"], 0)
        self.assertEqual(exchange(self.account, msg, self.fixture), [1])
        self.assertEqual(self.status(), bill)
        self.assertEqual(bill["calls"], 1)

    def test_missing_receipt_never_releases_money(self):
        msg = self.start()
        with (
            patch.object(simulator, "complete", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            broker.transact(self.storage, msg, self.fixture)
        with self.assertRaisesRegex(Halt, "missing receipt"):
            exchange(self.account, {"op": "reconcile"})
        with self.assertRaisesRegex(Halt, "reservation"):
            exchange(self.account, msg, self.fixture)
        self.assertEqual(self.status()["unknown"], 1)

    def test_changed_canary_fails_without_exposing_credential(self):
        msg = self.start()
        (self.storage / "simulator.key").write_text("invalid-secret-canary")
        with self.assertRaisesRegex(Halt, "broker unavailable") as error:
            exchange(self.account, msg, self.fixture)
        self.assertNotIn("invalid-secret-canary", str(error.exception))
        self.assertEqual(self.status()["unknown"], 1)
        self.assertEqual(list((self.storage / "provider").glob("*.json")), [])

    def test_invalid_and_mismatched_receipts(self):
        msg = self.start()
        exchange(self.account, msg, self.fixture)
        entry = restore(self.storage / "book.json")["calls"][0]
        path = self.storage / "provider" / (entry["id"] + ".json")
        original = restore(path)
        for change in (
            {"usage": None},
            {"model": "other"},
            {"id": "unrelated"},
            {"output": "[2]"},
            {"status": "partial"},
            {"output": "x" * 65537},
            {"usage": {**original["usage"], "output_tokens": True}},
            {"usage": {**original["usage"], "input_tokens": 3, "total_tokens": 6}},
        ):
            checkpoint(path, {**original, **change})
            with self.subTest(fields=list(change)), self.assertRaises(Halt):
                exchange(self.account, {**msg, "run": "another"}, self.fixture)
        self.assertEqual(len(restore(self.storage / "book.json")["calls"]), 1)

    def test_restricted_paths(self):
        with self.assertRaisesRegex(Halt, "shared runtime"):
            provision(ROOT / "forge" / "forbidden", self.limits)
        self.start()
        with self.assertRaisesRegex(ValueError, "separate"):
            rehearse(self.account, self.root / "examples", self.account / "test")
        self.account.chmod(0o755)
        with self.assertRaisesRegex(Halt, "private"):
            self.status()

    def test_full_rehearsal_after_worker_loss(self):
        provision(self.account, self.limits)
        folder = self.root / "examples"
        subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "examples/studio_replay.py"),
                "setup",
                str(folder),
            ],
            check=True,
            timeout=10,
        )
        run = self.root / "run"
        with (
            patch("forge.author.attempt", return_value={"error": {"stage": "worker"}}),
            self.assertRaisesRegex(Halt, "worker"),
        ):
            rehearse(self.account, folder, run)
        self.assertEqual(self.status()["calls"], 2)
        with patch.dict(os.environ, FORGE_SECRET="ambient-canary"):
            result = rehearse(self.account, folder, run, resume=True)
        self.assertEqual(result["status"], "qualified")
        self.assertFalse(result["paid_enabled"])
        self.assertEqual(result, rehearse(self.account, folder, run, resume=True))
        self.assertEqual(result["simulated_billing"]["usage"], self.status())
        self.assertEqual(self.status()["calls"], 4)
        secret = (self.storage / "simulator.key").read_bytes()
        for f in run.rglob("*"):
            if f.is_file():
                self.assertNotIn(secret, f.read_bytes())
                self.assertNotIn(b"ambient-canary", f.read_bytes())
        self.assertNotIn("SIMULATION_ONLY_", json.dumps(result))
        with self.assertRaisesRegex(Halt, "changed plan"):
            rehearse(self.account, folder, run, resume=True, rounds=2)
