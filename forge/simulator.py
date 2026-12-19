"""Local fixture provider. No remote endpoint or real keys are supported."""

import json
import re
import secrets

from .ledger import checkpoint, restore

MODEL = "forge-scripted-v1"


def tokens(text):
    """Exact for this synthetic model only: words, numbers or single punctuation."""
    return len(re.findall(r"\w+|[^\s\w]", text))


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def complete(envelope, credential, storage, fixture):
    """Persist an independent receipt before acknowledging the request."""
    if not secrets.compare_digest(credential, (storage / "simulator.key").read_text()):
        raise PermissionError("simulator authentication failed")
    identity = envelope["id"]
    path = storage / (identity + ".json")
    if path.exists():
        raise ValueError("duplicate dispatch")
    role = envelope["role"]
    request = json.loads(envelope["input"])
    if role == "author":
        value = fixture["program"]
        if "feedback" not in request:
            value[1]["shape"] = ["cylinder", 10, 12, -4, 0, 0, 24, 3]
    elif role == "requirements":
        value = {"spec": fixture["spec"], "interfaces": ["block", "corner", "channel"]}
    elif role == "challenger":
        value = fixture["edits"]
    else:
        raise ValueError("unsupported role")
    output = encode(value)
    if tokens(output) > envelope["max_output_tokens"]:
        raise ValueError("response would exceed cap")
    incoming, outgoing = tokens(envelope["input"]), tokens(output)
    receipt = {
        "id": identity,
        "model": MODEL,
        "status": "completed",
        "output": output,
        "usage": {
            "input_tokens": incoming,
            "output_tokens": outgoing,
            "total_tokens": incoming + outgoing,
        },
    }
    checkpoint(path, receipt)
    return receipt


def lookup(identity, storage):
    return restore(storage / (identity + ".json"))
