"""Vision wire adapter. Transport must be supplied by the metered host; no HTTP here."""

import base64
import json
import struct
import zlib
from copy import deepcopy
from hashlib import sha256

from .. import privacy, responses
from ..strict import key
from . import critic, viewport

MODEL = "gpt-6-astra"


def _instructions(text):
    return text.replace(
        "Decode each png_hex as a PNG image.",
        "Return one JSON object only. Use the attached images in order. Inspect the actual pixels. No CAD history is provided.",
    ).replace("If another view is available", "Only if can_request_view is true")


INSTRUCTIONS = _instructions(critic.INSTRUCTIONS)


def packet(public, step, *, camera=None):
    """One-shot public review for an arbitrary STEP. The caller controls the output path."""
    from . import session

    session.validate_public(public)
    views = []
    digest = None
    options = [{"preset": "full"}]
    if camera is not None:
        if "direction" not in viewport.camera(camera) or "extended" in camera:
            raise ValueError("expected a single supplementary view")
        options.append(camera)
    for query in options:
        report, png = viewport.inspect(step, query, expected=digest)
        digest = report["step_sha256"]
        if report["detail_limited"] or any(
            not v["visible_pixels"] for v in report["views"].values()
        ):
            raise ValueError("insufficient raster")
        views.append(critic.public_image(report, png))
    request = {
        "instructions": critic.INSTRUCTIONS,
        "brief": public["brief"],
        "parameters": public["parameters"],
        "spec": {
            "bounds": public["bounds"],
            "values": {k: v[0] for k, v in public["parameters"].items()},
        },
        "images": views,
        "can_request_view": False,
    }
    return body(request), {
        "step_sha256": digest,
        "request_id": key(request),
        "overview": views[0]["status"],
        "images": len(views),
        "dispatched": False,
    }


def _validate_image(raw, view):
    # Only accept the renderer's bounded, metadata-free RGB PNG format.
    if (
        len(raw) < 57
        or len(raw) > 8 * 1024**2
        or not raw.startswith(b"\x89PNG\r\n\x1a\n")
    ):
        raise ValueError("invalid internal PNG")
    offset = 8
    chunks = []
    for name in (b"IHDR", b"IDAT", b"IEND"):
        length = int.from_bytes(raw[offset : offset + 4], "big")
        end = offset + 8 + length
        if (
            raw[offset + 4 : offset + 8] != name
            or end + 4 > len(raw)
            or zlib.crc32(raw[offset + 4 : end])
            != int.from_bytes(raw[end : end + 4], "big")
        ):
            raise ValueError("invalid image chunk")
        chunks.append(raw[offset + 8 : end])
        offset = end + 4
    header, pixels, tail = chunks
    side = view["side"]
    if (
        len(header) != 13
        or header[8:] != bytes([8, 2, 0, 0, 0])
        or tail
        or offset != len(raw)
        or side not in (321, 641)
        or not 1 <= len(view["panel_order"]) <= 14
        or set(view["panel_order"]) != set(view["views"])
    ):
        raise ValueError("invalid view header")
    width, height = struct.unpack(">II", header[:8])
    if (
        not width
        or not height
        or width % side
        or height % side
        or width * height != side * side * len(view["panel_order"])
        or width * height > 2_500_000
    ):
        raise ValueError("inconsistent image dimensions")
    size = height * (1 + 3 * width)
    decoder = zlib.decompressobj()
    try:
        rows = decoder.decompress(pixels, size + 1)
    except zlib.error as exc:
        raise ValueError("invalid PNG compression") from exc
    if (
        len(rows) != size
        or not decoder.eof
        or decoder.unused_data
        or any(rows[:: 1 + 3 * width])
    ):
        raise ValueError("invalid image rows")


def _metadata(request, ticket):
    identity = key(request) if ticket is None else key([ticket, request])
    return {"data_gen_request": identity}


def body(request, *, ticket=None):
    privacy.check_request("reviewer", request)
    if (
        set(request) != privacy.FIELDS["reviewer"]
        or not isinstance(request["spec"], dict)
        or set(request["spec"]) != {"bounds", "values"}
        or request["instructions"]
        != critic.instructions(request["parameters"], request["spec"]["values"])
    ):
        raise ValueError("unexpected vision contract")
    data = deepcopy(request)
    del data["instructions"]
    if (
        not 1 <= len(data["images"]) <= 2
        or type(data["can_request_view"]) is not bool
        or (data["can_request_view"] and len(data["images"]) != 1)
    ):
        raise ValueError("invalid camera budget")
    images = []
    for view in data["images"]:
        if view.keys() - {
            "panel_order",
            "side",
            "views",
            "width_mm",
            "focus_mm",
            "camera",
            "coverage",
            "status",
            "png_hex",
        }:
            raise ValueError("unexpected review fields")
        raw = bytes.fromhex(view.pop("png_hex"))
        _validate_image(raw, view)
        images.append(
            {
                "type": "input_image",
                "detail": "original",
                "image_url": "data:image/png;base64,"
                + base64.b64encode(raw).decode("ascii"),
            }
        )
    return {
        "model": MODEL,
        "store": False,
        "stream": False,
        "tools": [],
        "truncation": "disabled",
        "instructions": _instructions(request["instructions"]),
        "max_output_tokens": 1024,
        "service_tier": "default",
        "metadata": _metadata(request, ticket),
        "text": {"format": {"type": "json_object"}},
        "input": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": json.dumps(
                            data,
                            allow_nan=False,
                            separators=(",", ":"),
                            sort_keys=ticket is not None,
                        ),
                    },
                    *images,
                ],
            }
        ],
    }


def transport_body(packet):
    """Preserve frozen packet identity; JSON mode requires JSON in user input."""
    wire = deepcopy(packet)
    wire["input"][0]["content"].append(
        {"type": "input_text", "text": "Return one JSON object."}
    )
    wire["reasoning"] = {"effort": "low"}
    return wire


def answer(response, request, *, ticket=None):
    if (
        not isinstance(response, dict)
        or response.get("model") != MODEL
        or response.get("metadata") != _metadata(request, ticket)
    ):
        raise ValueError("unbound vision response")
    return critic.validate_reply(responses.message_json(response), request)


class VisionReviewer:
    """Use with critic.review or session.run. The caller owns authorization and receipts."""

    def __init__(self, metered_call, *, repair_scope=None):
        if not callable(metered_call):
            raise TypeError("metered transport required")
        self.send = metered_call
        self.repair_scope = repair_scope
        self.digest = sha256(
            (MODEL + INSTRUCTIONS + ":json-input-low-v1").encode()
        ).hexdigest()

    def __call__(self, request):
        return answer(self.send(transport_body(body(request))), request)
