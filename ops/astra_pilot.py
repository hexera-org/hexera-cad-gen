"""Opt-in, fixed-corpus paid Astra vision pilot. Never dispatch from a CAD worker."""

import argparse
import json
import time
from copy import deepcopy
from http.client import HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger, live, responses
from data_gen.cad import astra, critic, edits, handoff, recipes, session
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import mechanical_vision

# Only previously inspected, nonconfidential synthetic packets. A caller
# cannot authorize arbitrary file contents by supplying a different hash.
MANIFEST = "36fea23ff7874c2733252759c6df5be368bb498d1869d93c538d7a6c6c8e2ca1"
FRESH = "01740414aaaad8dba09d7d713cd83c0a37a96ece24cd1ccc87c4a2a80e311f70"
INPUT_CAP = 2048
OUTPUT_CAP = 1024
LIMITS = {
    "calls": 18,
    "tokens": 18 * (INPUT_CAP + OUTPUT_CAP),
    "micro_usd": 2_000_000,
    # Charge even cached input at the most expensive short-context write rate.
    "input_rate": 25,
    "output_rate": 50,
    "max_output": OUTPUT_CAP,
}


def prepare(source):
    manifest = loads(critic._artifact(source, "brief.json", 65536))
    if key(manifest) not in (MANIFEST, FRESH):
        raise ValueError("unexpected public manifest")
    jobs = []
    for name, part in sorted(manifest["public"].items()):
        for i, digest in enumerate(part["request_ids"]):
            packet = loads(critic._artifact(source, f"{name}-{i}.request.json", 32768))
            if key(packet) != digest:
                raise ValueError("changed public packet")
            request = mechanical_vision.public_request(packet)
            if (
                request["brief"] != part["brief"]
                or packet["max_output_tokens"] != OUTPUT_CAP
            ):
                raise ValueError("unexpected review task")
            body = astra.transport_body(packet)
            jobs.append((name, i, packet, body))
    return manifest, jobs


def count(body):
    payload = {
        k: body[k]
        for k in ("model", "instructions", "input", "text", "tools", "reasoning")
    }
    connection = HTTPSConnection("api.openai.com", timeout=30)
    try:
        connection.request(
            "POST",
            "/v1/responses/input_tokens",
            json.dumps(payload, allow_nan=False).encode(),
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + live.credential(),
            },
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ledger.Halt("input count refused")
        data = loads(response.read(4097))
        if data["object"] != "response.input_tokens":
            raise ledger.Halt("invalid input count")
        return data["input_tokens"]
    finally:
        connection.close()


def receipt(reply, body, *, maximum=OUTPUT_CAP):
    # Validate newer cache-write details without relaxing the shared wire contract.
    normalized = deepcopy(reply)
    usage = normalized["usage"]
    details = usage["input_tokens_details"]
    writes = details.pop("cache_write_tokens", 0)
    ttl = details.pop("cache_write_tokens_details", None)
    if (
        type(writes) is not int
        or not 0 <= writes <= usage["input_tokens"] - details["cached_tokens"]
    ):
        raise ledger.Halt("invalid cache writes")
    if ttl is not None and (
        not isinstance(ttl, dict)
        or set(ttl) - {"ttl_30m_tokens", "ttl_12h_tokens"}
        or not all(type(n) is int and n >= 0 for n in ttl.values())
        or sum(ttl.values()) != writes
    ):
        raise ledger.Halt("unexpected cache write details")
    result = responses.usage(
        normalized,
        identity=body["metadata"]["data_gen_request"],
        model=astra.MODEL,
        incoming=usage["input_tokens"],
        maximum=maximum,
    )
    if not 0 < result["input"] <= INPUT_CAP:
        raise ledger.Halt("unexpected input usage")
    return {**result, "writes": writes}


def dispatch(book, job):
    name, i, packet, body = job
    reply, entry = metered(book, name, i, body, "reviewer")
    try:
        label = mechanical_vision.response_label(packet, reply)
        entry.update(label=label, decision=responses.message_json(reply))
    except (ValueError, TypeError, KeyError, IndexError, ledger.Halt):
        entry["trace"]["failure"] = "invalid_output"
        ledger.checkpoint(book.path, book.state)
        raise ledger.Halt("invalid pilot output") from None
    ledger.checkpoint(book.path, book.state)


def metered(book, name, i, body, stage):
    """Settle token usage before releasing any output to the caller."""
    maximum = book.state["limits"]["max_output"]
    if (
        book.state["limits"]["input_rate"] != LIMITS["input_rate"]
        or book.state["limits"]["output_rate"] != LIMITS["output_rate"]
        or type(maximum) is not int
        or not (
            maximum == OUTPUT_CAP or (stage == "author" and maximum in (2048, 4096))
        )
        or book.state["limits"]["micro_usd"] > LIMITS["micro_usd"]
        or book.state["limits"]["calls"] > LIMITS["calls"]
        or body.get("truncation") != "disabled"
        or body.get("reasoning") != {"effort": "low"}
        or body.get("model") != astra.MODEL
        or type(body.get("max_output_tokens")) is not int
        or body["max_output_tokens"] != maximum
        or body.get("service_tier") != "default"
        or body.get("tools") != []
        or body.get("store") is not False
        or body.get("stream") is not False
        or stage not in ("reviewer", "author")
    ):
        raise ledger.Halt("invalid pilot transport")
    state = book.state
    calls = state["calls"]
    identity = body["metadata"]["data_gen_request"]
    if book.usage()["unknown"] or any(c["request"] == identity for c in calls):
        raise ledger.Halt("unsettled or duplicate pilot request")
    reservation = ledger.reserve(calls, state["limits"], INPUT_CAP)
    incoming = count(body)
    if type(incoming) is not int or not 0 < incoming <= INPUT_CAP:
        raise ledger.Halt("input over pilot limit")
    entry = {
        **reservation,
        "request": identity,
        "stage": stage,
        "wire_digest": key(body),
        "case": [name, i],
        "preflight": incoming,
        "started_at": int(time.time()),
        "trace": {},
    }
    calls.append(entry)
    ledger.checkpoint(book.path, state)
    phase = "transport"
    try:
        reply = live.post(
            json.dumps(body, allow_nan=False).encode(), identity, entry["trace"]
        )
        phase = "receipt"
        # Retain private accounting fields for offline reconciliation, not raw
        # model text, hidden reasoning, arbitrary response fields or API keys.
        record = {
            k: reply.get(k)
            for k in (
                "id",
                "object",
                "model",
                "service_tier",
                "status",
                "metadata",
                "usage",
                "tools",
            )
        }
        record["output"] = [{"type": item["type"]} for item in reply.get("output", [])]
        entry["receipt"] = record
        entry["response_digest"] = key(reply)
        usage = receipt(reply, body, maximum=maximum)
        if any(c.get("provider_id") == usage["provider_id"] for c in calls):
            raise ledger.Halt("duplicate receipt")
        entry.update(
            **usage,
            state="settled",
            micro_usd=usage["input"] * state["limits"]["input_rate"]
            + usage["output"] * state["limits"]["output_rate"],
        )
        ledger.checkpoint(book.path, state)
        return reply, entry
    except Exception:  # noqa: BLE001 - persist the phase without exposing provider errors
        entry["trace"].setdefault("failure", phase)
        ledger.checkpoint(book.path, state)
        raise ledger.Halt("pilot stopped; inspect private ledger") from None


def _verify_call(entry, body, case, stage):
    usage = receipt(entry["receipt"], body, maximum=body["max_output_tokens"])
    if (
        entry["state"] != "settled"
        or entry["stage"] != stage
        or entry["case"] != case
        or entry["request"] != body["metadata"]["data_gen_request"]
        or entry["wire_digest"] != key(body)
        or entry["preflight"] != usage["input"]
        or any(entry[k] != v for k, v in usage.items())
        or entry["micro_usd"]
        != usage["input"] * LIMITS["input_rate"]
        + usage["output"] * LIMITS["output_rate"]
    ):
        raise ValueError("invalid pilot receipt")


def run(source, output, *, consent, cents, finish=False):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 200
        or output.resolve().is_relative_to(ROOT)
        or output.resolve().is_relative_to(source.resolve())
    ):
        raise ValueError("expected explicit 200-cent authorization and external output")
    manifest, jobs = prepare(source)
    plan = {
        "limits": LIMITS,
        "manifest": key(manifest),
        "model": astra.MODEL,
        "wires": [key(j[3]) for j in jobs],
    }
    if finish:
        recipes.private(output)
    with ledger.session(output, plan, resume=finish) as book:
        calls = book.state["calls"]
        if finish:
            if (
                len(calls) != 1
                or calls[0]["state"] != "settled"
                or "label" not in calls[0]
                or calls[0]["wire_digest"] != plan["wires"][0]
            ):
                raise ledger.Halt("expected exactly one settled canary")
            _verify_call(calls[0], jobs[0][3], list(jobs[0][:2]), "reviewer")
        else:
            ledger.durable(output / "plan.json", plan)
        for job in jobs[1:] if finish else jobs[:1]:
            dispatch(book, job)
            print(json.dumps(book.usage()), flush=True)
        if finish:
            book.state["result"] = {"status": "predicted", "predictions_id": key(calls)}
            ledger.checkpoint(book.path, book.state)


def verified_reviews(source, output):
    recipes.private(output)
    manifest, jobs = prepare(source)
    state = ledger.restore(output / "ledger.json")
    plan = loads(critic._artifact(output, "plan.json"))
    calls = state["calls"]
    if (
        key(plan) != state["plan"]
        or plan["manifest"] != key(manifest)
        or state["limits"] != LIMITS
        or state["result"] != {"status": "predicted", "predictions_id": key(calls)}
        or len({c["provider_id"] for c in calls}) != len(jobs)
    ):
        raise ValueError("incomplete pilot")
    answers = {}
    for (name, i, packet, body), entry, digest in zip(
        jobs, calls, plan["wires"], strict=True
    ):
        _verify_call(entry, body, [name, i], "reviewer")
        if digest != key(body):
            raise ValueError("changed plan")
        request = mechanical_vision.public_request(packet)
        decision = critic.validate_reply(entry["decision"], request)
        label = {"no_issue_observed": "keep", "unverified": "uncertain"}.get(
            decision["verdict"], decision.get("code")
        )
        if label != entry["label"]:
            raise ValueError("invalid prediction")
        answers.setdefault(name, []).append(label)
    return manifest, jobs, calls, answers


def score(source, output):
    manifest, _, _, answers = verified_reviews(source, output)
    return mechanical_vision.evaluate(source, manifest, answers, output / "score.json")


AUTHOR = (
    "You are the CAD author, not the reviewer. Check a visual finding against a public brief, the three rendered views and the existing JSON feature program in mm. The finding can be wrong. "
    'If correct as-is return {"tool":"submit"}. Otherwise return {"tool":"edit","steps":[...]} containing only the changed features, each an entire replacement with the same id or a new unique id to append a feature. '
    'A feature is {"id":"op2","op":"cut","shape":["y",x,y,z,length,radius]}. Positive-axis cylinders start at x,y,z. Box shape is ["box",x,y,z,dx,dy,dz]. '
    "Preserve all unrelated details, dimensions and coordinates. Correct the source of a defect; avoid redundant cuts. Use only literal numbers and these feature types. Return one JSON object, no explanation."
)


def replay_repairs(source, reviews, output):
    """Offline only. Replay the original blind repair cohort, not later clarifications."""
    recipes.private(output)
    manifest, jobs, review_calls, _ = verified_reviews(source, reviews)
    state = ledger.restore(output / "ledger.json")
    plan = loads(critic._artifact(output, "plan.json"))
    calls = state["calls"]
    if (
        key(manifest) != FRESH
        or plan["manifest"] != FRESH
        or key(plan) != state["plan"]
        or key(review_calls) != plan["review_id"]
        or state["result"]["predictions_id"] != key(calls)
        or len({c["provider_id"] for c in calls + review_calls}) != 2 * len(jobs)
    ):
        raise ValueError("invalid repair plan")
    truth = loads(critic._artifact(source, "private.json"))
    if key(truth) != manifest["commitment"]:
        raise ValueError("changed fixtures")
    rows = []
    for (name, i, _, wire), review, entry, digest in zip(
        jobs, review_calls, calls, plan["wires"], strict=True
    ):
        cases = truth["cases"][name]
        expected, steps = cases[i]
        program = mechanical_vision.program(steps)
        public = manifest["public"][name]
        data = {
            "brief": public["brief"],
            "columns": public["columns"],
            "program": program,
            "finding": review["decision"],
        }
        wire["instructions"] = AUTHOR
        wire["input"][0]["content"][0]["text"] = json.dumps(
            data, separators=(",", ":"), sort_keys=True
        )
        wire["metadata"] = {
            "data_gen_request": key(["repair", data, review["wire_digest"]])
        }
        _verify_call(entry, wire, [name, i], "author")
        if digest != key(wire):
            raise ValueError("changed author request")
        action = entry["action"]
        row = {
            "case": [name, i],
            "expected": expected,
            "tool": action and action["tool"],
            "exact": False,
        }
        rows.append(row)
        if action is None:
            continue
        if action != {"tool": "submit"}:
            handoff._validate_edit(action, program, {"parameters": {}})
            if action["tool"] != "edit":
                raise ValueError("unexpected replacement")
            program = session.patch(program, action["steps"])
        if any(set(s) != {"op", "id", "shape"} for s in program):
            raise ValueError("expected literal features")
        target = next(s for code, s in cases if code == "keep")
        with TemporaryDirectory() as tmp:
            ref = mechanical_vision.make(target, Path(tmp) / "ref")
            trial = mechanical_vision.make(
                [(s["op"], s["shape"]) for s in program], Path(tmp) / "trial"
            )
            comparison = edits.compare_files(ref, trial, {})
            if comparison["status"] != "pass":
                raise ValueError("unverified repair")
            residual = comparison["symmetric_difference_mm3"]
            row.update(exact=residual == 0, residual_mm3=residual)
    if loads(critic._artifact(output, "score.json")) != {
        "predictions_id": key(calls),
        "rows": rows,
    }:
        raise ValueError("repair replay mismatch")
    return {
        "cases": len(rows),
        "exact_repairs": sum(r["expected"] != "keep" and r["exact"] for r in rows),
        "untouched_controls": sum(
            r["expected"] == "keep" and r["tool"] == "submit" for r in rows
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("canary", "finish", "score", "replay-repairs")
    )
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--approve-cents", type=int)
    parser.add_argument("--send-public-images", action="store_true")
    args = parser.parse_args()
    if args.action == "replay-repairs":
        if args.reviews is None:
            parser.error("--reviews required for repair replay")
        print(json.dumps(replay_repairs(args.source, args.reviews, args.output)))
    elif args.action == "score":
        print(json.dumps(score(args.source, args.output)))
    else:
        run(
            args.source,
            args.output,
            consent=args.send_public_images,
            cents=args.approve_cents,
            finish=args.action == "finish",
        )
