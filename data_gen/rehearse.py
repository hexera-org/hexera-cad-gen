"""Exercise the isolated simulator with one shared, non-replenishing account."""

import json
import os
import subprocess
import sys
from pathlib import Path

from .authority import directory, provision_guard
from .isolation import ENV, ROOT, sandbox
from .ledger import Halt, validate
from .strict import loads


def private_location(account):
    for tree in (
        ROOT / "data_gen",
        Path("/usr"),
        Path(sys.prefix),
        Path(sys.base_prefix),
    ):
        if account.resolve().is_relative_to(tree.resolve()):
            raise Halt("broker directory inside shared runtime or kernel source")


def exchange(account, message, fixture=None):
    private_location(account)
    if account.is_symlink() or not account.is_dir() or account.stat().st_mode & 0o077:
        raise Halt("expected a private broker directory")
    guard = directory(account)
    private_location(guard)
    if guard.is_symlink() or not guard.is_dir() or guard.stat().st_mode & 0o077:
        raise Halt("broker storage identity: missing or unsafe spending authority")
    names = (
        "__init__",
        "broker",
        "strict",
        "ledger",
        "simulator",
        "responses",
        "privacy",
        "authority",
    )
    files = [
        (ROOT / "data_gen" / f"{name}.py", f"/src/data_gen/{name}.py") for name in names
    ]
    if fixture is not None:
        files.append((fixture, "/fixture.json"))
    argv = [
        *sandbox(account, files=files, cwd="/src", output_limit=4194304),
        "--bind",
        str(guard.resolve()),
        "/authority",
        "--",
        os.path.normpath(sys.executable),
        "-B",
        "-m",
        "data_gen.broker",
    ]
    try:
        process = subprocess.run(
            argv,
            env=ENV,
            input=json.dumps(message, allow_nan=False).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=True,
        )
        reply = loads(process.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Halt("broker interrupted; inspect account before resuming") from None
    if reply["ok"] is not True:
        raise Halt(reply["reason"])
    return reply["value"]


def provision(account, limits, *, wire=False):
    validate(limits)
    private_location(account)
    account.mkdir(mode=0o700, parents=True, exist_ok=False)
    provision_guard(account)
    return exchange(account, {"op": "initialize", "limits": limits, "wire": wire})
