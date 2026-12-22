"""Durable offline spending state outside the restorable account directory.

The authority lock covers dispatch and mirror repair. Persist the authority
first, so a crash can only leave the mirror behind. Never reconstruct the
authority from the mirror. This is not protection against rolling back both.
"""

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

from .ledger import Halt, checkpoint, restore
from .strict import key


def directory(account):
    return account.with_name("." + account.name + ".data-gen-authority")


def location(root):
    stat = root.stat()
    return [stat.st_dev, stat.st_ino]


def provision_guard(account):
    guard = directory(account)
    guard.mkdir(mode=0o700, exist_ok=False)
    (guard / "lock").touch(mode=0o600, exist_ok=False)
    for folder in (guard, guard.parent):
        fd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def guard_for(root):
    # Direct test harness and isolated process see the same mounted inodes.
    return (
        Path("/authority") if root == Path("/work/account") else directory(root.parent)
    )


def binding(guard):
    return [location(guard), location(guard / "lock")]


def persist(root, book):
    guard = guard_for(root)
    if book["policy"]["authority"] != binding(guard):
        raise Halt("spending authority identity changed")
    book["revision"] += 1
    checkpoint(guard / "state.json", book)
    checkpoint(root / "book.json", book)


def _require_file(file):
    if not file.is_file() or file.is_symlink() or file.stat().st_nlink != 1:
        raise Halt("unsafe or missing spending state")


@contextmanager
def locked_book(root, operation):
    guard = guard_for(root)
    if not guard.is_dir() or guard.is_symlink() or guard.stat().st_mode & 0o077:
        raise Halt("missing or unsafe spending authority")
    _require_file(guard / "lock")
    with (guard / "lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # A concurrent persist atomically replaces both checkpoints. Even
        # stat can observe an unlinked old inode if run before acquiring the lock.
        for file in (guard / "lock", guard / "state.json", root / "book.json"):
            _require_file(file)
        state = restore(guard / "state.json")
        mirror = restore(root / "book.json")
        if (
            type(state.get("revision")) is not int
            or state["revision"] <= 0
            or type(state.get("paused")) is not bool
        ):
            raise Halt("invalid spending authority state")
        policy = state["policy"]
        if (
            policy["authority"] != binding(guard)
            or not os.path.samestat(os.fstat(lock.fileno()), (guard / "lock").stat())
            or policy["location"] != location(root)
            or key(policy) != key(mirror["policy"])
        ):
            raise Halt("broker storage identity changed")
        if any(c.get("state") not in ("reserved", "settled") for c in mirror["calls"]):
            raise Halt("invalid call state in mirror")
        # Reconciliation still requires the provider inventory and matching
        # receipts. Never refund an outstanding reservation on recovery.
        if key(state) != key(mirror) and (
            operation not in ("reconcile", "pause")
            or type(mirror.get("revision")) is not int
            or not 0 < mirror["revision"] < state["revision"]
        ):
            raise Halt("authority and mirror disagree; no dispatch")
        yield state
