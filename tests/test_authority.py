import fcntl
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data_gen import authority, broker, simulator
from data_gen.ledger import Halt, checkpoint, restore
from data_gen.rehearse import exchange, provision
from data_gen.strict import key, loads


class Rollback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.account = self.root / "account"
        self.storage = self.account / "account"
        self.guard = authority.directory(self.account)
        limits = loads(
            (Path(__file__).resolve().parents[1] / "examples/account.json").read_bytes()
        )
        policy = provision(self.account, {**limits, "calls": 1})
        self.fixture = self.root / "fixture.json"
        self.fixture.write_text('{"edits":[1]}')
        self.msg = {
            "op": "call",
            "role": "challenger",
            "account": policy["account"],
            "plan": "p",
            "run": "a",
            "position": 1,
            "request": {},
            "limits": limits,
            "fixture": key({"edits": [1]}),
        }

    def test_checkpoint_metadata_checked_only_under_lock(self):
        stat = Path.stat
        inspected = set()
        paths = {self.guard / "state.json", self.storage / "book.json"}

        def checked(path, **kwargs):
            if path in paths:
                # A second open file description must be unable to acquire
                # the authority lock while either checkpoint is inspected.
                with (
                    (self.guard / "lock").open("r+") as other,
                    self.assertRaises(BlockingIOError),
                ):
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                inspected.add(path)
            return stat(path, **kwargs)

        with patch.object(Path, "stat", checked):
            broker.transact(self.storage, {"op": "status"})
        self.assertEqual(inspected, paths)

    def test_linked_checkpoints_remain_rejected(self):
        for path in (self.guard / "state.json", self.storage / "book.json"):
            alias = self.root / "alias"
            alias.hardlink_to(path)
            with self.assertRaisesRegex(Halt, "unsafe or missing"):
                broker.transact(self.storage, {"op": "status"})
            alias.unlink()

    def test_previous_snapshot_does_not_restore_spending_power(self):
        old = self.root / "snapshot"
        shutil.copytree(self.account, old)
        self.assertEqual(exchange(self.account, self.msg, self.fixture), [1])
        shutil.rmtree(self.storage / "provider")
        shutil.copytree(old, self.account, dirs_exist_ok=True)
        with self.assertRaisesRegex(Halt, "disagree"):
            exchange(self.account, {**self.msg, "run": "b"}, self.fixture)
        with self.assertRaisesRegex(Halt, "missing receipt"):
            exchange(self.account, {"op": "reconcile"})
        state = restore(self.guard / "state.json")
        self.assertEqual(len(state["calls"]), 1)
        self.assertEqual(state["calls"][0]["state"], "settled")

    def test_authority_written_before_mirror_and_send(self):
        def lose_mirror(path, state):
            if path.name == "book.json":
                raise OSError("simulated crash")
            checkpoint(path, state)

        with (
            patch.object(authority, "checkpoint", side_effect=lose_mirror),
            patch.object(simulator, "complete") as send,
            self.assertRaises(OSError),
        ):
            broker.transact(self.storage, self.msg, self.fixture)
        send.assert_not_called()
        self.assertEqual(
            restore(self.guard / "state.json")["calls"][0]["state"], "reserved"
        )
        with self.assertRaisesRegex(Halt, "disagree"):
            exchange(self.account, self.msg, self.fixture)

    def test_reconcile_after_debit_recovers_without_second_send(self):
        def lose_ack(path, state):
            if path.name == "book.json" and state["calls"][0]["state"] == "settled":
                raise OSError("lost mirror")
            checkpoint(path, state)

        with (
            patch.object(authority, "checkpoint", side_effect=lose_ack),
            self.assertRaises(OSError),
        ):
            broker.transact(self.storage, self.msg, self.fixture)
        self.assertEqual(exchange(self.account, {"op": "reconcile"})["calls"], 1)
        self.assertEqual(exchange(self.account, self.msg, self.fixture), [1])
        with self.assertRaisesRegex(Halt, "budget"):
            exchange(self.account, {**self.msg, "run": "b"}, self.fixture)

    def test_paused_state_survives_stale_mirror(self):
        path = self.storage / "book.json"
        stale = path.read_bytes()
        exchange(self.account, {"op": "pause"})
        path.write_bytes(stale)
        exchange(self.account, {"op": "reconcile"})
        with self.assertRaisesRegex(Halt, "paused"):
            exchange(self.account, self.msg, self.fixture)

    def test_missing_or_replaced_authority_never_reinitialized(self):
        self.guard.rename(self.root / "moved")
        with self.assertRaisesRegex(Halt, "authority"):
            exchange(self.account, self.msg, self.fixture)
        shutil.copytree(self.root / "moved", self.guard)
        with self.assertRaisesRegex(Halt, "identity"):
            exchange(self.account, self.msg, self.fixture)
