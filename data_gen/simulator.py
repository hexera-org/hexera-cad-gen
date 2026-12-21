"""Local fixture provider. No remote endpoint or real keys are supported."""

import json
import re
import secrets
from copy import deepcopy
from hashlib import sha256

from . import responses
from .ledger import Halt, checkpoint, restore
from .strict import key, loads

MODEL = "data-gen-scripted-v1"


def tokens(text):
    """Exact for this synthetic model only: words, numbers or single punctuation."""
    return len(re.findall(r"\w+|[^\s\w]", text))


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def input_tokens(envelope):
    return tokens(encode(envelope["body"]) if "body" in envelope else envelope["input"])


def visible_tokens(receipt):
    """Count only readable fixture messages, not reasoning summaries or metadata."""
    visible = 0
    for item in receipt.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict):
                field = {"output_text": "text", "refusal": "refusal"}.get(
                    part.get("type")
                )
                if field and isinstance(part.get(field), str):
                    visible += tokens(part[field])
    return visible


def register(storage, credential):
    checkpoint(
        storage / "registration", {"verifier": sha256(credential.encode()).hexdigest()}
    )


def complete(envelope, credential, storage, fixture):
    """Persist only a billing record before acknowledging the request."""
    verifier = restore(storage / "registration")["verifier"]
    if not secrets.compare_digest(sha256(credential.encode()).hexdigest(), verifier):
        raise PermissionError("simulator authentication failed")
    identity = envelope["id"]
    path = storage / (identity + ".json")
    if path.exists():
        raise ValueError("duplicate dispatch")
    response = render(envelope, fixture)
    checkpoint(path, billing_record(response, envelope))
    return response


def render(envelope, fixture):
    """Deterministic fixture-only reconstruction in memory, never a second send."""
    identity = envelope["id"]
    role = envelope["role"]
    request = json.loads(envelope.get("body", envelope)["input"])
    if role == "author":
        value = deepcopy(fixture["program"])
        if "feedback" not in request:
            value[1]["shape"] = ["cylinder", 10, 12, -4, 0, 0, 24, 3]
    elif role == "requirements":
        value = {"spec": fixture["spec"], "interfaces": ["block", "corner", "channel"]}
    elif role == "challenger":
        value = fixture["edits"]
    else:
        raise ValueError("unsupported role")
    output = encode(responses.wrap(role, value) if "body" in envelope else value)
    if tokens(output) > envelope["max_output_tokens"]:
        raise ValueError("response would exceed cap")
    incoming, outgoing = input_tokens(envelope), tokens(output)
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
    if "body" in envelope:
        receipt.update(
            object="response",
            service_tier=envelope["body"]["service_tier"],
            tools=envelope["body"]["tools"],
            id="resp_" + identity,
            metadata=envelope["body"]["metadata"],
            error=None,
            incomplete_details=None,
            output=[
                {
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": output}],
                }
            ],
        )
        receipt["usage"].update(
            input_tokens_details={"cached_tokens": 0},
            output_tokens_details={"reasoning_tokens": 0},
        )
    return receipt


def billing_record(response, envelope):
    """Project to fixed identifiers, counters and a digest, not output items."""
    identity = envelope["id"]
    incoming = input_tokens(envelope)
    if "body" in envelope:
        bill = responses.usage(
            response,
            identity=identity,
            model=MODEL,
            incoming=incoming,
            maximum=envelope["max_output_tokens"],
        )
        if bill["provider_id"] != "resp_" + identity:
            raise Halt("simulated response identity mismatch")
        visible = visible_tokens(response)
    else:
        if (
            not isinstance(response, dict)
            or set(response) != {"model", "id", "status", "output", "usage"}
            or response["model"] != MODEL
            or response["id"] != identity
            or response["status"] != "completed"
            or not isinstance(response["output"], str)
            or len(response["output"].encode()) > 65536
        ):
            raise Halt("provider receipt mismatch")
        visible = tokens(response["output"])
        counts = response["usage"]
        if (
            not isinstance(counts, dict)
            or any(type(n) is not int for n in counts.values())
            or counts
            != {
                "input_tokens": incoming,
                "output_tokens": visible,
                "total_tokens": incoming + visible,
            }
        ):
            raise Halt("inconsistent token usage")
        bill = {
            "input": incoming,
            "output": visible,
            "cached": 0,
            "reasoning": 0,
            "provider_id": identity,
            "provider_status": "completed",
        }
    return {
        "model": MODEL,
        "id": identity,
        "status": bill["provider_status"],
        "usage": {
            "input_tokens": bill["input"],
            "output_tokens": bill["output"],
            "total_tokens": bill["input"] + bill["output"],
            "cached_tokens": bill["cached"],
            "reasoning_tokens": bill["reasoning"],
            "visible_tokens": visible,
        },
        "wire": "body" in envelope,
        "digest": key(response),
    }


def lookup(identity, storage):
    return restore(storage / (identity + ".json"))


def exchange_once(envelope, credential, storage, fixture):
    """Local wire drill only: exactly one send, no redirects or blind retries."""
    status, headers, body = dispatch(envelope, credential, storage, fixture)
    if (
        type(status) is not int
        or status != 200
        or not isinstance(headers, dict)
        or headers.get("x-request-id") != "sim_" + envelope["id"]
        or headers.get("content-type") != "application/json"
        or type(body) is not bytes
        or len(body) > 262144
    ):
        raise Halt("unconfirmed simulated transport; reservation retained")
    try:
        return loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Halt("invalid simulated response; reservation retained") from None


def dispatch(envelope, credential, storage, fixture):
    """In-memory status, headers and bytes, not a client or a provider contract."""
    result = complete(envelope, credential, storage, fixture)
    return (
        200,
        {"x-request-id": "sim_" + envelope["id"], "content-type": "application/json"},
        encode(result).encode(),
    )
