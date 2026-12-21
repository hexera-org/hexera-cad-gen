"""Single-writer, crash-conservative accounting for offline role calls."""

import fcntl
import json
import os
import secrets
import tempfile
from contextlib import contextmanager
from copy import deepcopy

from .strict import key, loads


class Halt(RuntimeError):
    """Infrastructure and budget errors must not become author feedback."""


def durable(path, data):
    body = json.dumps(data, sort_keys=True, allow_nan=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(body)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def checkpoint(path, state):
    durable(path, {**state, "checksum": key(state)})


def restore(path):
    state = loads(path.read_bytes())
    checksum = state.pop("checksum", None)
    if checksum != key(state):
        raise Halt("damaged accounting checkpoint")
    return state


def validate(limits):
    if (
        not isinstance(limits, dict)
        or set(limits)
        != {"calls", "tokens", "micro_usd", "input_rate", "output_rate", "max_output"}
        or any(type(v) is not int or v <= 0 for v in limits.values())
        or limits["max_output"] > 65536
    ):
        raise ValueError(
            "expected positive integer offline caps and micro-USD rates, max_output <= 65536"
        )


def totals(entries):
    return {
        "calls": len(entries),
        "tokens": sum(c["input"] + c["output"] for c in entries),
        "micro_usd": sum(c["micro_usd"] for c in entries),
        "unknown": sum(c["state"] != "settled" for c in entries),
    }


def reserve(entries, limits, incoming):
    maximum = limits["max_output"]
    cost = incoming * limits["input_rate"] + maximum * limits["output_rate"]
    usage = totals(entries)
    if (
        usage["calls"] + 1 > limits["calls"]
        or usage["tokens"] + incoming + maximum > limits["tokens"]
        or usage["micro_usd"] + cost > limits["micro_usd"]
    ):
        raise Halt("insufficient budget for worst-case call")
    return {
        "state": "reserved",
        "input": incoming,
        "output": maximum,
        "micro_usd": cost,
    }


@contextmanager
def session(root, plan, *, resume=False, retry_unknown=False):
    validate(plan["limits"])
    if not resume:
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (root / "lock").open("r+" if resume else "x+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = root / "ledger.json"
        if not resume:
            checkpoint(
                path,
                {
                    "plan": key(plan),
                    "run_id": secrets.token_hex(16),
                    "limits": plan["limits"],
                    "calls": [],
                    "result": None,
                },
            )
        state = restore(path)
        if any("reply" in call for call in state["calls"]):
            raise Halt("legacy full-response ledger; quarantine required")
        if state["plan"] != key(plan) or state["limits"] != plan["limits"]:
            raise Halt("changed plan or budget")
        yield Ledger(path, state, retry_unknown)


class Ledger:
    def __init__(self, path, state, retry_unknown):
        self.path = path
        self.state = state
        self.retry_unknown = retry_unknown
        self.position = 0

    def usage(self):
        return totals(self.state["calls"])

    def dispatch(self, role, send, request, *, validate_action=None):
        limits = self.state["limits"]
        calls = self.state["calls"]
        self.position += 1
        identity = key([self.position, role, request])
        previous = [c for c in calls if c["position"] == self.position]
        if previous:
            last = previous[-1]
            if last["request"] != identity:
                raise Halt("replay diverged; refusing new dispatch")
            if last["state"] == "settled":
                if "action" not in last or key(last["action"]) != last["digest"]:
                    raise Halt("no verified action for replay")
                if validate_action is None:
                    raise Halt("action validator required for replay")
                try:
                    action = validate_action(deepcopy(last["action"]), request)
                except ValueError:
                    raise Halt("invalid stored action") from None
                if key(action) != last["digest"]:
                    raise Halt("noncanonical stored action")
                return action
            if not self.retry_unknown:
                raise Halt("uncertain call; reservation retained")
        # Offline meter only: count serialized bytes as synthetic token units.
        incoming = len(json.dumps(request, allow_nan=False).encode())
        maximum = limits["max_output"]
        entry = {
            **reserve(calls, limits, incoming),
            "position": self.position,
            "role": role,
            "request": identity,
        }
        calls.append(entry)
        checkpoint(self.path, self.state)
        try:
            reply, used = send(request, maximum)
            if type(used) is not int or not 0 < used <= maximum:
                raise Halt("invalid usage")
            entry.update(
                state="settled",
                output=used,
                micro_usd=incoming * limits["input_rate"]
                + used * limits["output_rate"],
            )
            checkpoint(self.path, self.state)
        except Exception:  # noqa: BLE001 - suppress provider exception details
            raise Halt("unsettled adapter call; check ledger") from None
        if validate_action is None:
            return reply
        # Settle first. A crash or rejected response must never trigger another
        # dispatch or leave unvalidated content in a recovery checkpoint.
        action = validate_action(reply, request)
        entry.update(action=deepcopy(action), digest=key(action))
        checkpoint(self.path, self.state)
        return action

    def finish(self, result):
        if any(c["position"] > self.position for c in self.state["calls"]):
            raise Halt("replay terminated before previously observed calls")
        self.state["result"] = {**result, "offline_usage": self.usage()}
        checkpoint(self.path, self.state)
        return self.state["result"]
