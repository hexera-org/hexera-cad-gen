"""Exercise the isolated simulator with one shared, non-replenishing account."""

import argparse
import json
import os
import subprocess
import sys
from functools import partial
from pathlib import Path

from .authority import directory, provision_guard
from .broker import ROLES
from .invariants import contract
from .isolation import ENV, ROOT, sandbox
from .ledger import Halt, checkpoint, durable, session, validate
from .strict import key, loads
from .studio import evidence_hash, studio


def private_location(account):
    for tree in (ROOT / "forge", Path("/usr"), Path(sys.prefix), Path(sys.base_prefix)):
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
        "authority",
    )
    files = [(ROOT / "forge" / f"{name}.py", f"/src/forge/{name}.py") for name in names]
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
        "forge.broker",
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


def rehearse(account, fixtures, root, *, resume=False, workers=2, rounds=3):
    if (
        type(workers) is not int
        or type(rounds) is not int
        or not 1 <= workers <= 16
        or not 1 <= rounds <= 10
    ):
        raise ValueError("invalid workers or rounds")
    directories = (
        root.resolve(),
        account.resolve(),
        fixtures.resolve(),
        directory(account).resolve(),
    )
    if any(
        a.is_relative_to(b)
        for i, a in enumerate(directories)
        for j, b in enumerate(directories)
        if i != j
    ):
        raise ValueError("keep account, role fixtures and runs separate")
    policy = exchange(account, {"op": "status"})["policy"]
    brief = loads((fixtures / "brief.json").read_bytes())
    limits = loads((fixtures / "config.json").read_bytes())["limits"]
    # Fixed model and local fixture files, never commands from the role config.
    inputs = {role: fixtures / (role + ".json") for role in ROLES}
    for f in inputs.values():
        if not f.is_file() or f.is_symlink():
            raise ValueError("expected regular role fixture")
    plan = {
        "policy": policy,
        "brief": brief,
        "invariants": contract(brief),
        "limits": limits,
        "fixtures": {r: key(loads(p.read_bytes())) for r, p in inputs.items()},
        "code": {
            str(p.relative_to(ROOT)): key(p.read_text())
            for p in [
                *(ROOT / "forge").glob("*.py"),
                ROOT / "designs.py",
                ROOT / "generate.py",
                ROOT / "elasticity.py",
            ]
        },
        "workers": workers,
        "rounds": rounds,
    }
    with session(root, plan, resume=resume) as ledger:
        state = ledger.state
        base = {
            "account": policy["account"],
            "plan": state["plan"],
            "run": state["run_id"],
        }

        def dispatch(role, request):
            ledger.position += 1
            return exchange(
                account,
                {
                    **base,
                    "op": "call",
                    "position": ledger.position,
                    "role": role,
                    "request": request,
                    "limits": limits,
                    "fixture": plan["fixtures"][role],
                },
                inputs[role],
            )

        if state["result"] is None:
            name = f"execution-{len(list(root.glob('execution-*'))):04d}"
            result = studio(
                brief,
                root / name,
                {r: partial(dispatch, r) for r in ROLES},
                {r: f"{policy['model']}:{r}" for r in ROLES},
                rounds=rounds,
                workers=workers,
            )
            bill = exchange(account, {**base, "op": "verify", "count": ledger.position})
            state["result"] = {
                **result,
                "execution": name,
                "evidence_hash": evidence_hash(root / name),
                "simulated_billing": bill,
                "paid_enabled": False,
                "wire_format": "openai-responses" if policy["wire"] else "fixture",
            }
            checkpoint(ledger.path, state)
        result = state["result"]
        expected = result["simulated_billing"]
        actual = exchange(
            account, {**base, "op": "verify", "count": expected["usage"]["calls"]}
        )
        if (
            actual != expected
            or evidence_hash(root / result["execution"]) != result["evidence_hash"]
        ):
            raise Halt("changed evidence or receipts")
        durable(root / "report.json", result)
        return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="action", required=True)
    for op in ("init", "status", "reconcile", "run", "pause", "unpause"):
        sub = commands.add_parser(op)
        sub.add_argument("account", type=Path)
        if op == "init":
            sub.add_argument("limits", type=Path)
            sub.add_argument(
                "--responses",
                action="store_true",
                help="offline OpenAI Responses wire rehearsal only",
            )
        if op == "run":
            sub.add_argument("fixtures", type=Path)
            sub.add_argument("output", type=Path)
            sub.add_argument("--resume", action="store_true")
    args = p.parse_args()
    try:
        return execute(args)
    except (Halt, OSError, ValueError) as exc:
        p.exit(2, f"offline rehearsal halted: {exc}\n")


def execute(args):
    if args.action == "init":
        result = provision(
            args.account, loads(args.limits.read_bytes()), wire=args.responses
        )
    elif args.action == "run":
        result = rehearse(args.account, args.fixtures, args.output, resume=args.resume)
    else:
        result = exchange(args.account, {"op": args.action})
    print(json.dumps(result, sort_keys=True, indent=2))
    return int(args.action == "run" and result["status"] != "qualified")


if __name__ == "__main__":
    raise SystemExit(main())
