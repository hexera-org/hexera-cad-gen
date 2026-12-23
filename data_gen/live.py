"""Opt-in single-run OpenAI transport. Never run in the geometry sandbox."""

import base64
import json
import re
import time
from copy import deepcopy
from http.client import HTTPSConnection

from . import ledger, privacy, responses
from .isolation import ROOT
from .strict import key, loads

MODEL = "gpt-5.4-mini-2026-03-17"
CONTEXT = 400_000
MAXIMUM = 4096


def credential():
    path = ROOT.parent / ".env"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ledger.Halt("invalid credential file")
    entries = re.findall(
        r"""(?m)^[ \t]*(?:export[ \t]+)?OPENAI_API_KEY[ \t]*=[ \t]*(.*)$""",
        path.read_text(),
    )
    if len(entries) == 1:
        match = re.fullmatch(
            r"""(["']?)(sk-[a-zA-Z0-9_-]{16,512})\1(?:\s+#.*)?""", entries[0].strip()
        )
        if match:
            return match[2]
    raise ledger.Halt("missing or ambiguous credential")


def post(body, identity, trace):
    connection = HTTPSConnection("api.openai.com", timeout=120)
    try:
        connection.request(
            "POST",
            "/v1/responses",
            body,
            {
                "Content-Type": "application/json",
                "X-Client-Request-Id": identity,
                "Authorization": "Bearer " + credential(),
            },
        )
        response = connection.getresponse()
        trace["http_status"] = response.status
        request_id = response.getheader("x-request-id")
        if isinstance(request_id, str) and re.fullmatch(
            r"req_[a-fA-F0-9]{16,64}", request_id
        ):
            trace["http_request_id"] = request_id
        if response.status != 200:
            trace["failure"] = "http_error"
            raise ledger.Halt("provider error")
        raw = response.read(1048577)
        if len(raw) > 1048576:
            trace["failure"] = "oversized_response"
            raise ledger.Halt("oversized response")
        try:
            return loads(raw)
        except (ValueError, RecursionError):
            trace["failure"] = "invalid_json"
            raise ledger.Halt("invalid response") from None
    finally:
        connection.close()


def _preview_body(request, identity, send_sections):
    # Raw mask bytes never go to text. No file paths, model-supplied URLs or
    # arbitrary image bytes are accepted, even with image transfer enabled.
    data = deepcopy(request)
    panels = data["feedback"].get("sections", {})
    image = None
    if panels and send_sections is True:
        from .cad.slices import sheet

        image = base64.b64encode(sheet(panels)).decode("ascii")
    for panel in panels.values():
        del panel["mask"]
    body = responses.request_body("author", data, MODEL, MAXIMUM, identity)
    if send_sections is True:
        body["instructions"] += (
            " Request sections in build or inspect to see the reimported solid. "
            "Panels from left to right in sorted requested axis order: x shows Y right Z up, y shows X right Z up, z shows X right Y up. "
            "Navy material, white empty, red excess, cyan missing per your gauges. Pixels approximate; use measured volumes to decide."
        )
    if image:
        body["input"] = [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": body["input"]},
                    {
                        "type": "input_image",
                        "image_url": "data:image/png;base64," + image,
                        "detail": "high",
                    },
                ],
            }
        ]
    return body


def propose(book, request, *, send_sections=False, stage="author"):
    privacy.check_request("author", request)
    if stage not in ("brief", "checks", "author"):
        raise ledger.Halt("invalid design stage")
    if stage == "brief":
        if set(request) != {"instructions", "brief"}:
            raise ledger.Halt("invalid goal request")
    elif set(request["spec"]) != {"bounds"}:
        raise ledger.Halt("nonpublic spec")
    if stage == "checks" and set(request) != {
        "instructions",
        "brief",
        "spec",
        "parameters",
    }:
        raise ledger.Halt("unexpected gauge input")
    state = book.state
    calls = state["calls"]
    if book.usage()["unknown"]:
        raise ledger.Halt("unsettled call")
    identity = key([state["run_id"], len(calls), stage, request])
    if stage == "author":
        body = _preview_body(request, identity, send_sections)
        body["instructions"] += (
            " Reserve the final call for submit. Use inspect to check your own geometry before submission when budget permits."
        )
    else:
        body = responses.request_body("author", request, MODEL, MAXIMUM, identity)
    body["text"] = {"format": {"type": "json_object"}}
    body["reasoning"] = {"effort": "low"}
    wire = json.dumps(body, allow_nan=False).encode()
    if len(wire) > 131072:
        raise ledger.Halt("oversized request")
    # Reserve the entire model context, not an estimate based on prompt bytes.
    entry = ledger.reserve(calls, state["limits"], CONTEXT)
    entry.update(
        request=identity,
        wire_digest=key(body),
        stage=stage,
        started_at=int(time.time()),
    )
    calls.append(entry)
    ledger.checkpoint(book.path, state)
    trace = {}
    entry["trace"] = trace
    phase = "transport"
    try:
        reply = post(wire, identity, trace)
        phase = "missing_usage"
        incoming = reply["usage"]["input_tokens"]
        phase = "receipt_schema"
        for field, expected in (
            ("model", MODEL),
            ("service_tier", "default"),
            ("metadata", body["metadata"]),
        ):
            if reply.get(field) != expected:
                phase = "receipt_" + field
                raise ledger.Halt("invalid receipt")
        usage = responses.usage(
            reply, identity=identity, model=MODEL, incoming=incoming, maximum=MAXIMUM
        )
        if incoming > CONTEXT:
            phase = "context_overflow"
            raise ledger.Halt("invalid receipt")
        if any(c.get("provider_id") == usage["provider_id"] for c in calls):
            phase = "duplicate_receipt"
            raise ledger.Halt("invalid receipt")
    except Exception as exc:
        trace.setdefault(
            "failure", "timeout" if isinstance(exc, TimeoutError) else phase
        )
        ledger.checkpoint(book.path, state)
        raise
    limits = state["limits"]
    entry.update(
        **usage,
        state="settled",
        micro_usd=incoming * limits["input_rate"]
        + usage["output"] * limits["output_rate"],
    )
    ledger.checkpoint(book.path, state)
    try:
        action = responses.message_json(reply)
        if not isinstance(action, dict):
            raise ledger.Halt("invalid action")
        privacy.check_payload(action)
    except Exception:
        trace["failure"] = "invalid_output"
        ledger.checkpoint(book.path, state)
        raise
    return action


def limits(turns, cents):
    # Integer micro-USD per token rounded up; no discount for cached input.
    return {
        "calls": turns,
        "tokens": turns * (CONTEXT + MAXIMUM),
        "micro_usd": cents * 10000,
        "input_rate": 1,
        "output_rate": 5,
        "max_output": MAXIMUM,
    }


def pilot(
    task,
    root,
    turns,
    cents,
    consent,
    *,
    send_sections=False,
    from_goal=False,
    candidates=1,
    focus=None,
    billet_milling=False,
):
    from .cad.competition import budgets
    from .cad.invention import generate, validate_goal
    from .cad.session import starts, validate

    if (
        consent is not True
        or type(from_goal) is not bool
        or type(billet_milling) is not bool
        or (billet_milling and not from_goal)
        or type(send_sections) is not bool
        or not 2 <= turns <= 8
        or not 1 <= cents <= 100
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("invalid live authorization or directory")
    budgets(turns - (2 if from_goal else 0), candidates)
    if focus is not None:
        from .cad.corpus import direction

        if not from_goal:
            raise ValueError("cannot steer a frozen task")
        direction(focus)
    if from_goal:
        validate_goal(task, turns)
    else:
        validate(task)
    plan = {
        "limits": limits(turns, cents),
        "model": MODEL,
        "task": key(task),
        "send_sections": send_sections,
        "from_goal": from_goal,
        "candidates": candidates,
        "exploration_cell": focus,
        "billet_milling": billet_milling,
    }
    with ledger.session(root, plan) as book:

        def adapter(stage, request):
            try:
                return propose(book, request, send_sections=send_sections, stage=stage)
            except Exception:  # noqa: BLE001 - never log provider errors or retry
                raise ConnectionError("live session stopped") from None

        if from_goal:
            result = generate(
                task,
                root / "design",
                adapter,
                MODEL,
                turns,
                candidates=candidates,
                focus=focus,
                billet_milling=billet_milling,
            )
        else:
            result = starts(
                task,
                root / "design",
                lambda req: adapter("author", req),
                MODEL,
                turns,
                candidates=candidates,
            )
        summary = {**result, "model": MODEL, "conservative_usage": book.usage()}
        book.state["result"] = summary
        ledger.checkpoint(book.path, book.state)
        return summary
