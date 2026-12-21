"""Single-account offline broker. Only the fixed simulator is reachable."""

import os
import re
import secrets
import sys
from pathlib import Path

from . import privacy, responses, simulator
from .authority import binding, guard_for, location, locked_book, persist
from .ledger import Halt, reserve, totals, validate
from .strict import key, loads

ROLES = ("requirements", "author", "challenger")
RATES = ("input_rate", "output_rate", "max_output")


def initialize(root, limits, wire=False):
    validate(limits)
    if type(wire) is not bool:
        raise ValueError("invalid rehearsal mode")
    guard = guard_for(root)
    if (guard / "state.json").exists():
        raise Halt("authority already provisioned")
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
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
        "authority": binding(guard),
        "wire": wire,
    }
    persist(root, {"policy": policy, "calls": [], "paused": False, "revision": 0})
    return policy


def settlement(entry, receipt, limits):
    """Validate the independent no-content receipt, including on recovery."""
    if not isinstance(receipt, dict) or set(receipt) != {
        "model",
        "id",
        "status",
        "usage",
        "digest",
        "wire",
    }:
        raise Halt("invalid provider envelope")
    wire = entry["wire"]
    if (
        receipt["model"] != simulator.MODEL
        or receipt["status"] not in ("completed", "failed", "incomplete")
        or receipt["wire"] is not wire
        or receipt["id"] != entry["id"]
        or not isinstance(receipt["digest"], str)
        or not re.fullmatch("[0-9a-f]{64}", receipt["digest"])
    ):
        raise Halt("provider receipt mismatch")
    usage = receipt["usage"]
    incoming = entry["input"]
    if (
        not isinstance(usage, dict)
        or set(usage)
        != {
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "cached_tokens",
            "reasoning_tokens",
            "visible_tokens",
        }
        or any(type(v) is not int or v < 0 for v in usage.values())
        or usage["input_tokens"] != incoming
        or usage["cached_tokens"] > incoming
        or usage["total_tokens"] != incoming + usage["output_tokens"]
        or usage["output_tokens"] > limits["max_output"]
    ):
        raise Halt("inconsistent token usage")
    outgoing = usage["output_tokens"]
    if usage["visible_tokens"] + usage["reasoning_tokens"] > outgoing:
        raise Halt("simulated usage cannot cover visible output")
    if not wire and (
        receipt["status"] != "completed"
        or not outgoing
        or usage["visible_tokens"] != outgoing
        or usage["cached_tokens"]
    ):
        raise Halt("inconsistent token usage")
    return {
        **entry,
        "state": "settled",
        "output": outgoing,
        "cached": usage["cached_tokens"],
        "reasoning": usage["reasoning_tokens"],
        "provider_status": receipt["status"],
        "provider_id": ("resp_" if wire else "") + entry["id"],
        "receipt": key(receipt),
        "micro_usd": incoming * limits["input_rate"] + outgoing * limits["output_rate"],
    }


def transact(root, message, fixture_path=None):
    with locked_book(root, message["op"]) as book:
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
            persist(root, book)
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
            persist(root, book)
            return totals(calls)
        if op == "unpause":
            if totals(calls)["unknown"]:
                raise Halt("reconcile before unpausing")
            book["paused"] = False
            persist(root, book)
            return {"paused": False}
        if message["account"] != policy["account"]:
            raise Halt("wrong account")
        run = message["run"]
        if not all(
            isinstance(message[k], str) and message[k].strip() for k in ("run", "plan")
        ):
            raise Halt("invalid run identity")
        local = [c for c in calls if c["run"] == run]
        if any(c["plan"] != message["plan"] for c in local):
            raise Halt("changed plan")
        if expected != actual or any(c["state"] != "settled" for c in calls):
            raise Halt("outstanding reservation; reconcile first")
        if op == "verify":
            if type(message["count"]) is not int or len(local) != message["count"]:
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
        privacy.check_request(message["role"], message["request"])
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
        if position <= len(local):
            entry = local[position - 1]
            if entry["id"] != identity or entry["request_digest"] != key(envelope):
                raise Halt("divergent request")
            record = simulator.lookup(identity, storage)
            if key(record) != entry["receipt"]:
                raise Halt("changed receipt")
            if record["status"] != "completed":
                raise Halt("Responses completion unsuccessful")
        elif book["paused"] is not False:
            raise Halt("account paused")
        fixture = loads(fixture_path.read_bytes())
        if key(fixture) != message["fixture"]:
            raise Halt("changed role fixture")
        if position <= len(local):
            receipt = simulator.render(envelope, fixture)
            if key(simulator.billing_record(receipt, envelope)) != key(record):
                raise Halt("fixture replay mismatch")
        else:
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
            persist(root, book)
            send = simulator.exchange_once if policy["wire"] else simulator.complete
            receipt = send(
                envelope, (root / "simulator.key").read_text(), storage, fixture
            )
            record = simulator.billing_record(receipt, envelope)
            if key(record) != key(simulator.lookup(identity, storage)):
                raise Halt("acknowledgement does not match stored receipt")
            calls[-1] = settlement(entry, record, limits)
            persist(root, book)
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
