"""Deterministic, bounded data-gen attachment in a STEP Part 21 header comment."""

import base64
import json
import zlib
from hashlib import sha256

from ..strict import loads
from . import integrity

VERSION = "data-gen/history/1"
LIMIT = 4_000_000
HEADER = b"ISO-10303-21;\nHEADER;\n"
MARKER = b"/* data-gen/history/1 zlib+base64 sha256\n"
UNITS = {
    "length": "mm",
    "angle": "degree",
    "area": "mm2",
    "volume": "mm3",
    "geometric_inertia": "mm5",
}
QUALIFICATION = {
    "scope": "sampled_cad_checks_only",
    "manufacturing_qualified": False,
    "novelty_established": False,
}


def validate(record):
    required = {
        "schema",
        "design_id",
        "family",
        "role",
        "units",
        "handedness",
        "source",
        "intent",
        "measured_step",
        "operations",
        "tested_settings",
        "edit_effects",
        "construction_graph",
        "qualification",
        "geometry_step_sha256",
        "brep",
        "runtime",
    }
    if not isinstance(record, dict) or record.keys() != required:
        raise ValueError("incomplete history")
    try:
        source = record["source"]
        graph = record["brep"]
        operations = record["operations"]
        nodes = record["construction_graph"]
        if (
            record["schema"] != VERSION
            or record["units"] != UNITS
            or record["handedness"] != "right"
            or encode(record["qualification"]) != encode(QUALIFICATION)
            or not isinstance(source["program"], list)
            or len(nodes) != len(source["program"])
            or not 1 <= len(operations) <= 64
            or not 1 <= len(record["tested_settings"]) <= 64
            or record["tested_settings"][0]["values"] != source["values"]
            or len(graph["faces"]) != record["measured_step"]["faces"]
            or [i for node in nodes for i in node["operations"]]
            != list(range(len(operations)))
            or any(
                node["feature"] != feature["id"]
                for node, feature in zip(nodes, source["program"], strict=True)
            )
        ):
            raise ValueError("inconsistent history")
        integrity.coverage(record)
        integrity.topology(record)
        integrity.tool_properties(record)
        integrity.sketch_solutions(record)
        integrity.finishes(record)
    except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError("invalid history structure") from exc


def digest(blob):
    return sha256(blob).hexdigest()


def encode(record):
    return json.dumps(
        record, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def attach(bare, record):
    if (
        not bare.startswith(HEADER)
        or MARKER in bare
        or record["schema"] != VERSION
        or record["geometry_step_sha256"] != digest(bare)
    ):
        raise ValueError("wrong STEP attachment target")
    raw = encode(record)
    if len(raw) > LIMIT:
        raise ValueError("oversized STEP history")
    encoded = base64.b64encode(zlib.compress(raw, 9))
    lines = b"\n".join(encoded[i : i + 72] for i in range(0, len(encoded), 72))
    block = MARKER + digest(raw).encode() + b"\n" + lines + b"\n*/\n"
    step = HEADER + block + bare[len(HEADER) :]
    if len(step) > LIMIT:
        raise ValueError("oversized annotated STEP")
    return step


def extract(step):
    if (
        len(step) > LIMIT
        or not step.startswith(HEADER + MARKER)
        or step.count(MARKER) != 1
    ):
        raise ValueError("expected one bounded history attachment")
    block, end, rest = step[len(HEADER + MARKER) :].partition(b"\n*/\n")
    checksum, _, lines = block.partition(b"\n")
    if not end or len(checksum) != 64:
        raise ValueError("invalid history header")
    try:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(
            base64.b64decode(lines.replace(b"\n", b""), validate=True), LIMIT + 1
        )
        if (
            not decoder.eof
            or decoder.unused_data
            or len(raw) > LIMIT
            or digest(raw).encode() != checksum
        ):
            raise ValueError("damaged STEP history")
        record = loads(raw)
        validate(record)
        bare = HEADER + rest
        if (
            not isinstance(record, dict)
            or record.get("schema") != VERSION
            or raw != encode(record)
            or record.get("geometry_step_sha256") != digest(bare)
        ):
            raise ValueError("history and geometry disagree")
    except (zlib.error, RecursionError) as exc:
        raise ValueError("malformed STEP history") from exc
    return bare, record


def sidecar(step):
    _, record = extract(step)
    data = (
        encode(
            {
                "step_sha256": digest(step),
                "history_sha256": digest(encode(record)),
                "history": record,
            }
        )
        + b"\n"
    )
    if len(data) > LIMIT:
        raise ValueError("oversized sidecar")
    return data
