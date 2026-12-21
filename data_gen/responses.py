"""OpenAI Responses API wire contract. No HTTP client, credentials or retries."""

import json
from copy import deepcopy

from . import privacy
from .ledger import Halt
from .strict import loads


def obj(**fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def array(item, minimum=0, maximum=64):
    return {"type": "array", "items": item, "minItems": minimum, "maxItems": maximum}


def schema(role):
    string = {"type": "string"}
    integer = {"type": "integer", "minimum": 0}
    number = {"type": "number"}
    null = {"type": "null"}
    # Keep the offline broker independent of the native CAD runtime.
    shape = array({"anyOf": [string, number]}, 5, 56)
    if role == "author":
        step = obj(
            id=string, op={"type": "string", "enum": ["add", "cut"]}, shape=shape
        )
        return obj(program=array(step, 1))
    if role == "challenger":
        edit = obj(
            id=string,
            kind={"type": "string", "enum": ["control", "mutant"]},
            step=string,
            replace={"anyOf": [shape, null]},
            target={"anyOf": [string, null]},
        )
        return obj(edits=array(edit, 3))
    if role != "requirements":
        raise ValueError("unknown role")
    region = {
        "id": string,
        "expect": {"type": "string", "enum": ["void", "material"]},
        "shape": shape,
        "except": array(shape, 0, 16),
    }
    openings = obj(
        **{a + b: {"anyOf": [integer, null]} for a in "xyz" for b in ("min", "max")}
    )
    return obj(
        spec=obj(
            bounds=array(number, 6, 6),
            topology=obj(cavities=integer, handles=integer),
            openings=openings,
            coaxial_taper={"anyOf": [obj(center_mm=array(number, 2, 2)), null]},
            rectangular_pocket={
                "anyOf": [
                    obj(
                        center_mm=array(number, 2, 2),
                        floor_z_mm=number,
                        angle_deg=number,
                    ),
                    null,
                ]
            },
            regions=array(obj(**region), 2),
            parameter_regions=array(obj(**region, cad_only={"type": "boolean"}), 1),
        ),
        interfaces=array(string, 1),
    )


def request_body(role, request, model, maximum, identity):
    """Only operator-authored instructions go in the privileged field."""
    privacy.check_request(role, request)
    privacy.check_payload([model, identity])
    data = dict(request)
    instructions = data.pop("instructions")
    if role == "author":
        instructions = instructions.replace(
            "Return ONLY a JSON array of",
            "Return a JSON object with program, an array of",
        )
    elif role == "challenger":
        instructions = instructions.replace(
            "Return a JSON array of", "Return a JSON object with edits, an array of"
        )
    else:
        instructions += " Use [] for absent exclusions, null for unspecified opening counts, coaxial_taper and rectangular_pocket, and false for non-CAD-only parameter fixtures."
    return {
        "model": model,
        "service_tier": "default",
        "instructions": instructions,
        "input": json.dumps(
            data, sort_keys=True, allow_nan=False, separators=(",", ":")
        ),
        "metadata": {"data_gen_request": identity},
        "max_output_tokens": maximum,
        "store": False,
        "stream": False,
        "tools": [],
        "truncation": "disabled",
        "text": {
            "format": {
                "type": "json_schema",
                "name": "data_gen_" + role,
                "strict": True,
                "schema": schema(role),
            }
        },
    }


def wrap(role, value):
    """Encode a scripted answer in the strict object-root wire format."""
    if role != "requirements":
        return {"program" if role == "author" else "edits": value}
    result = deepcopy(value)
    spec = result["spec"]
    spec.setdefault("rectangular_pocket", None)
    spec.setdefault("coaxial_taper", None)
    sides = spec.setdefault("openings", {})
    for a in "xyz":
        for b in ("min", "max"):
            sides.setdefault(a + b, None)
    for r in spec["regions"] + spec["parameter_regions"]:
        r.setdefault("except", [])
    for r in spec["parameter_regions"]:
        r.setdefault("cad_only", False)
    return result


def conforms(value, rule):
    """Validate just the closed schema subset constructed above, not arbitrary schemas."""
    if "anyOf" in rule:
        return any(conforms(value, r) for r in rule["anyOf"])
    kind = rule["type"]
    if kind == "object":
        return (
            isinstance(value, dict)
            and value.keys() == rule["properties"].keys()
            and all(conforms(value[k], v) for k, v in rule["properties"].items())
        )
    if kind == "array":
        return (
            isinstance(value, list)
            and rule["minItems"] <= len(value) <= rule["maxItems"]
            and all(conforms(v, rule["items"]) for v in value)
        )
    if kind == "string":
        return isinstance(value, str) and ("enum" not in rule or value in rule["enum"])
    if kind == "number":
        return type(value) in (float, int)
    if kind == "integer":
        return type(value) is int and value >= rule["minimum"]
    if kind == "boolean":
        return type(value) is bool
    return kind == "null" and value is None


def usage(response, *, identity, model, incoming, maximum):
    """Validate the bill separately from whether a model answer can be used."""
    try:
        counts = response["usage"]
        tokens = counts["input_tokens"], counts["output_tokens"], counts["total_tokens"]
        cached = counts["input_tokens_details"]["cached_tokens"]
        reasoning = counts["output_tokens_details"]["reasoning_tokens"]
        if (
            response["object"] == "response"
            and response["service_tier"] == "default"
            and response["tools"] == []
            and set(counts)
            == {
                "input_tokens",
                "input_tokens_details",
                "output_tokens",
                "output_tokens_details",
                "total_tokens",
            }
            and set(counts["input_tokens_details"]) == {"cached_tokens"}
            and set(counts["output_tokens_details"]) == {"reasoning_tokens"}
            and isinstance(response["output"], list)
            and all(
                item["type"] in ("reasoning", "message") for item in response["output"]
            )
            and response["status"] in ("completed", "incomplete", "failed")
            and isinstance(response["id"], str)
            and response["id"].startswith("resp_")
            and response["metadata"] == {"data_gen_request": identity}
            and response["model"] == model
            and all(type(n) is int and n >= 0 for n in (*tokens, cached, reasoning))
            and tokens[0] == incoming
            and tokens[1] <= maximum
            and sum(tokens[:2]) == tokens[2]
            and cached <= incoming
            and reasoning <= tokens[1]
        ):
            return {
                "input": incoming,
                "output": tokens[1],
                "cached": cached,
                "reasoning": reasoning,
                "provider_id": response["id"],
                "provider_status": response["status"],
            }
    except (KeyError, TypeError):
        pass
    raise Halt("unconfirmed Responses usage")


def message_json(response):
    """Release one complete assistant message; never accept a tool call or prefix."""
    try:
        if (
            response["status"] != "completed"
            or response.get("error") is not None
            or response.get("incomplete_details") is not None
        ):
            raise Halt("Responses completion unsuccessful")
        messages = []
        for item in response["output"]:
            if item["type"] == "reasoning":
                continue
            if (
                item["type"] != "message"
                or item["status"] != "completed"
                or item["role"] != "assistant"
            ):
                raise Halt("unexpected Responses output")
            messages.append(item)
        (message,) = messages
        (part,) = message["content"]
        if part["type"] != "output_text":
            raise Halt("refused or unsupported Responses content")
        text = part["text"]
        if not isinstance(text, str) or len(text.encode()) > 65536:
            raise Halt("invalid Responses payload length")
        return loads(text)
    except (KeyError, TypeError, ValueError, RecursionError):
        raise Halt("malformed Responses output") from None


def answer(response, role):
    value = message_json(response)
    try:
        if not conforms(value, schema(role)):
            raise Halt("wrong Responses schema")
        if role != "requirements":
            return value["program" if role == "author" else "edits"]
        spec = value["spec"]
        if spec["rectangular_pocket"] is None:
            del spec["rectangular_pocket"]
        if spec["coaxial_taper"] is None:
            del spec["coaxial_taper"]
        openings = {k: v for k, v in spec.pop("openings").items() if v is not None}
        if openings:
            spec["openings"] = openings
        return value
    except (KeyError, TypeError, ValueError, RecursionError):
        raise Halt("malformed Responses output") from None
