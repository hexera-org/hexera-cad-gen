"""CAD-specific offline proposal protocol. No transport or historical accounts."""

import json

from ..privacy import check_payload
from ..responses import obj
from ..strict import key, loads
from .catalog import CATALOG, defaults, design
from .package import build, encode, publish


def request(family, feedback):
    brief = CATALOG[family]
    params = {
        name: {"type": "integer", "minimum": lo, "maximum": hi}
        for name, (lo, _, hi) in brief["ranges"].items()
    }
    payload = {"family": family, "brief": brief, "feedback": feedback}
    check_payload(payload)
    return {
        "instructions": "Select component dimensions in mm; fins is a count. Ranges are minimum, nominal, maximum. Correct any reported violation.",
        "input": json.dumps(payload, sort_keys=True),
        "store": False,
        "tools": [],
        "text": {
            "format": {
                "type": "json_schema",
                "strict": True,
                "name": "cad_v1_parameters",
                "schema": obj(parameters=obj(**params)),
            }
        },
    }


def attempt(family, propose, record):
    feedback = []
    for turn in range(1, 4):
        message = request(family, feedback)
        row = {"turn": turn, "request_id": key(message)}
        raw = propose(message)
        try:
            if type(raw) is not bytes or len(raw) > 2048:
                raise ValueError
            answer = loads(raw)
            if type(answer) is not dict or set(answer) != {"parameters"}:
                raise ValueError
        except (ValueError, RecursionError):
            code = "invalid_response"
        else:
            p = answer["parameters"]
            try:
                design(family, p)
            except ValueError as exc:
                code = str(exc)
            else:
                # Kernel or infrastructure failures must not be retried as bad proposals.
                files = build(family, p)
                record(
                    dict(
                        **row,
                        status="accepted",
                        parameters=p,
                        design_id=loads(files["manifest.json"])["design_id"],
                    )
                )
                return files
        feedback.append(code)
        record(dict(**row, status="rejected", code=code))
    raise ValueError("attempt limit")


def reference(message):
    return encode({"parameters": defaults(loads(message["input"])["family"])})


def collection(root):
    root.mkdir(mode=0o700, exist_ok=False)
    cases = {}
    shapes = set()
    with (root / "attempts.jsonl").open("xb") as stream:
        for family in sorted(CATALOG):

            def record(row, family=family):
                stream.write(
                    (
                        json.dumps(dict(family=family, **row), sort_keys=True) + "\n"
                    ).encode()
                )
                stream.flush()

            files = attempt(family, reference, record)
            shape = key(loads(files["metadata.json"])["measured_step"])
            if shape in shapes:
                raise ValueError("duplicate geometry signature")
            shapes.add(shape)
            cases[family] = publish(root / family, files)
    summary = {
        "source": "scripted_reference",
        "parents": cases,
        "distinct_measurements": len(shapes),
    }
    (root / "collection.json").write_bytes(encode(summary))
    return summary
