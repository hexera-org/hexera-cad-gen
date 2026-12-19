"""Single-account offline broker. Only the fixed simulator is reachable."""

import fcntl
import os
import secrets
import sys
from pathlib import Path

from . import responses, simulator
from .ledger import Halt, checkpoint, reserve, restore, totals, validate
from .strict import key, loads

ROLES = ("requirements", "author", "challenger")
RATES = ("input_rate", "output_rate", "max_output")


def location(root):
    # A copied directory must not silently replenish a local rehearsal quota.
    # This is NOT distributed enforcement or protection from in-place rollback.
    stat = root.stat()
    return [stat.st_dev, stat.st_ino]


def initialize(root, limits, wire=False):
    validate(limits)
    if type(wire) is not bool:
        raise ValueError("invalid rehearsal mode")
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    (root / "lock").touch(mode=0o600, exist_ok=False)
    provider = root / "provider"
    provider.mkdir(mode=0o700)
    # Generated inside the worker. No credential option, environment read or
    # network backend exists. Only the simulation account owns this canary.
    credential = "SIMULATION_ONLY_" + secrets.token_hex(32)
    with (root / "simulator.key").open("x") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(credential)
        f.flush()
        os.fsync(f.fileno())
    simulator.register(provider, credential)
    policy = {
        "account": secrets.token_hex(16),
        "model": simulator.MODEL,
        "limits": limits,
        "location": location(root),
        "wire": wire,
    }
    checkpoint(root / "book.json", {"policy": policy, "calls": [], "paused": False})
    return policy


def settlement(entry, receipt, limits):
    """Match the exact provider, call, usage and payload before releasing funds."""
    if entry.get("wire"):
        bill = responses.usage(
            receipt,
            identity=entry["id"],
            model=simulator.MODEL,
            incoming=entry["input"],
            maximum=limits["max_output"],
        )
        if bill["provider_id"] != "resp_" + entry["id"]:
            # Only the local simulator has this deterministic provider ID.
            raise Halt("simulated response identity mismatch")
        # This lower bound uses the fixture tokenizer ONLY. A real provider
        # can count non-visible formatting in addition to text and reasoning.
        if simulator.visible_tokens(receipt) > bill["output"] - bill["reasoning"]:
            raise Halt("simulated usage cannot cover visible output")
        # Cached tokens are a subset of input; reasoning a subset of output.
        # Reserve full input price even for caches in this synthetic tariff.
        return {
            **entry,
            **bill,
            "state": "settled",
            "receipt": key(receipt),
            "micro_usd": bill["input"] * limits["input_rate"]
            + bill["output"] * limits["output_rate"],
        }
    if not isinstance(receipt, dict) or set(receipt) != {
        "model",
        "id",
        "status",
        "output",
        "usage",
    }:
        raise Halt("invalid provider envelope")
    text = receipt["output"]
    if (
        receipt["model"] != simulator.MODEL
        or receipt["status"] != "completed"
        or receipt["id"] != entry["id"]
        or not isinstance(text, str)
        or len(text.encode()) > 65536
    ):
        raise Halt("provider receipt mismatch")
    usage = receipt["usage"]
    incoming = entry["input"]
    outgoing = simulator.tokens(text)
    if (
        not isinstance(usage, dict)
        or any(type(v) is not int for v in usage.values())
        or usage
        != {
            "input_tokens": incoming,
            "output_tokens": outgoing,
            "total_tokens": incoming + outgoing,
        }
        or not 0 < outgoing <= limits["max_output"]
    ):
        raise Halt("inconsistent token usage")
    return {
        **entry,
        "state": "settled",
        "output": outgoing,
        "receipt": key(receipt),
        "micro_usd": incoming * limits["input_rate"] + outgoing * limits["output_rate"],
    }


def transact(root, message, fixture_path=None):
    # Keep the stable lock inode separate from the atomically replaced book.
    # Serialize the complete simulated transaction, including receipt lookup.
    with (root / "lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = root / "book.json"
        book = restore(path)
        policy = book["policy"]
        if policy.get("location") != location(root):
            raise Halt("broker storage identity changed")
        if policy["model"] != simulator.MODEL or type(policy["wire"]) is not bool:
            raise Halt("invalid simulator policy")
        calls = book["calls"]
        storage = root / "provider"
        limits = policy["limits"]
        op = message["op"]
        if op == "pause":
            book["paused"] = True
            checkpoint(path, book)
            return {"paused": True}
        expected = {c["id"] for c in calls}
        actual = {p.stem for p in storage.glob("*.json")}
        if len(expected) != len(calls) or actual - expected:
            raise Halt("unmatched provider receipts")
        # Never dispatch past a corrupt or missing receipt, including a
        # different run's. Status may expose unconfirmed reservations but
        # only explicit reconciliation can settle them.
        for i, entry in enumerate(calls):
            if (
                entry["state"] not in ("reserved", "settled")
                or entry.get("wire") is not policy["wire"]
            ):
                raise Halt("invalid call state or wire mode")
            if entry["state"] == "reserved" and op != "reconcile":
                continue
            if entry["id"] not in actual:
                raise Halt("missing receipt; reservation retained")
            receipt = simulator.lookup(entry["id"], storage)
            settled = settlement(entry, receipt, limits)
            if entry["state"] == "settled" and settled != entry:
                raise Halt("changed receipt")
            calls[i] = settled
        if op == "status":
            return {"policy": policy, "usage": totals(calls), "paused": book["paused"]}
        if op == "reconcile":
            checkpoint(path, book)
            return totals(calls)
        if op == "unpause":
            if totals(calls)["unknown"]:
                raise Halt("reconcile before unpausing")
            book["paused"] = False
            checkpoint(path, book)
            return {"paused": False}
        if message["account"] != policy["account"]:
            raise Halt("wrong account")
        run = message["run"]
        local = [c for c in calls if c["run"] == run]
        if any(c["plan"] != message["plan"] for c in local):
            raise Halt("changed plan")
        if expected != actual or any(c["state"] != "settled" for c in calls):
            raise Halt("outstanding reservation; reconcile first")
        if op == "verify":
            if len(local) != message["count"]:
                raise Halt("replay ended early")
            return {"usage": totals(local), "digest": key(local)}
        if op != "call" or message["role"] not in ROLES:
            raise Halt("unknown operation")
        caps = message["limits"]
        validate(caps)
        if any(caps[k] != limits[k] for k in RATES) or any(
            c["caps"] != key(caps) for c in local
        ):
            raise Halt("changed rate or output cap")
        position = message["position"]
        if type(position) is not int or not 1 <= position <= len(local) + 1:
            raise Halt("unordered dispatch")
        text = simulator.encode(message["request"])
        identity = key(
            [
                policy["account"],
                run,
                message["plan"],
                position,
                message["role"],
                message["fixture"],
                caps,
                text,
            ]
        )
        if position <= len(local):
            entry = local[position - 1]
            if entry["id"] != identity:
                raise Halt("divergent request")
            receipt = simulator.lookup(identity, storage)
            if key(receipt) != entry["receipt"]:
                raise Halt("changed receipt")
        else:
            if book["paused"] is not False:
                raise Halt("account paused")
            fixture = loads(fixture_path.read_bytes())
            if key(fixture) != message["fixture"]:
                raise Halt("changed role fixture")
            envelope = {
                "id": identity,
                "role": message["role"],
                "model": policy["model"],
                "input": text,
                "max_output_tokens": limits["max_output"],
            }
            if policy["wire"]:
                envelope["body"] = responses.request_body(
                    message["role"],
                    message["request"],
                    policy["model"],
                    limits["max_output"],
                    identity,
                )
            incoming = simulator.input_tokens(envelope)
            reserve(local, caps, incoming)
            entry = {
                **reserve(calls, limits, incoming),
                "id": identity,
                "run": run,
                "plan": message["plan"],
                "caps": key(caps),
                "role": message["role"],
                "position": position,
                "wire": policy["wire"],
                "request_digest": key(envelope),
            }
            calls.append(entry)
            checkpoint(path, book)
            receipt = simulator.complete(
                envelope, (root / "simulator.key").read_text(), storage, fixture
            )
            if key(receipt) != key(simulator.lookup(identity, storage)):
                raise Halt("acknowledgement does not match stored receipt")
            calls[-1] = settlement(entry, receipt, limits)
            checkpoint(path, book)
        # A malformed model response with a valid bill is still billed.
        if policy["wire"]:
            return responses.answer(receipt, message["role"])
        return loads(receipt["output"])


def main():
    try:
        raw = sys.stdin.buffer.read(262145)
        if len(raw) > 262144:
            raise Halt("request exceeds broker limit")
        message = loads(raw)
        root = Path("/work/account")
        if message["op"] == "initialize":
            result = initialize(root, message["limits"], message.get("wire", False))
        else:
            result = transact(root, message, Path("/fixture.json"))
        print(simulator.encode({"ok": True, "value": result}))
    except Halt as exc:
        print(simulator.encode({"ok": False, "reason": str(exc)}))
    except Exception:  # noqa: BLE001 - never export provider exceptions or tracebacks
        print(
            simulator.encode(
                {"ok": False, "reason": "broker unavailable; check receipts"}
            )
        )


if __name__ == "__main__":
    main()
