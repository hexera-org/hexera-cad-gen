"""Single-use, interleaved Astra production screen. No CAD or repair feedback."""

import argparse
import json
import time
from pathlib import Path

from data_gen import ledger, privacy, responses
from data_gen.cad import critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, autodrive_pilot, grid_pilot, motion_pilot, vehicle_pilot

FAMILIES = ("drive", "bellcrank", "rotor", "caliper", "panel", "housing")
ROUNDS = 10
SCHEMA = "scale/1"
LIMITS = {
    **astra_pilot.LIMITS,
    "calls": 6,
    "tokens": 6 * 6144,
    "max_output": 4096,
    "micro_usd": 1_536_000,
}


def task(family, i):
    """Public requirements and independent private dimension challenge."""
    if family == "drive":
        pitch = 110 + 3 * i
        brief = autodrive_pilot.BRIEF.replace(
            "pitch=120 mm and regenerate at 132",
            f"pitch={pitch} mm and regenerate across 108..148",
        ).replace(
            "0.16..0.24 radial",
            "0.19..0.21 nominal radial (allow +/-0.015 radius error on pin and bore each within 0.16..0.24)",
        )
        brief += " Require midpoint section perpendicular to line of bore centers for lever, rod and horn each >=12 mm2 area and >=9 mm4 second moment about centroidal Z. Prefer generous reserve."
        return (
            brief,
            autodrive_pilot.AUTHOR.replace('"pitch":120', f'"pitch":{pitch}'),
            {"pitch": pitch},
            {"pitch": 145 - 3 * i},
        )
    if family == "bellcrank":
        reach = 54 + 2 * i
        brief = motion_pilot.BRIEFS[family].replace(
            "reach=55; also regenerate at reach=62",
            f"reach={reach}; also regenerate across reach=54..74",
        )
        return brief, motion_pilot.AUTHOR, {"reach": reach}, {"reach": 73 - 2 * i}
    if family == "caliper":
        travel, spacing = 5 + i, 37 + i
        brief = (
            motion_pilot.BRIEFS[family]
            .replace(
                "Y=-40 and +40", f"Y=-offset and +offset (dimension offset={spacing})"
            )
            .replace("travel=7", f"travel={travel}")
            .replace(
                "at travel=10",
                "across travel=5..15 and offset=37..46, moving both pins and matching bores",
            )
        )
        return (
            brief,
            motion_pilot.AUTHOR,
            {"travel": travel, "offset": spacing},
            {"travel": 15 - i if i != 5 else 11, "offset": 46 - i},
        )
    if family == "panel":
        span, count = 620 + 26 * i, 5 + i % 4
        brief = (
            vehicle_pilot.BRIEFS[family]
            .replace("812.8", str(span))
            .replace("ribs=9", f"ribs={count}")
            .replace(
                ">=4 mm web to every other opening and",
                ">=5 mm web to every other opening and >=4 mm",
            )
        )
        brief += " Allow span 600..960 and ribs 5..9."
        return (
            brief,
            vehicle_pilot.AUTHOR,
            {"span": span, "ribs": count, "chord": 406.4},
            {"span": 950 - 25 * i, "ribs": count + 1},
        )
    if family == "rotor":
        n = 24 + i
        brief = (
            vehicle_pilot.BRIEFS[family]
            .replace("24..36 straight", f"{n} straight")
            .replace("length 50..53, width 4..6", "length 52, width 5")
        )
        brief += " Both flat tracks must start no farther out than R103.5. Rebuild with 24..36 vanes; each mid-pitch corridor R93..157 must clear a 10 mm wide gauge at Z8.01..16.99."
        return (
            brief,
            vehicle_pilot.AUTHOR,
            {"vanes": n},
            {"vanes": 36 - i if i != 6 else 35},
        )
    if family != "housing":
        raise ValueError("unexpected family")
    r, n = 10 + i, 4 + i % 3
    brief = (
        f"Design a two-part flanged plain bearing cartridge: housing and sleeve coaxial with Z, dimensions journal={r} and bolts={n}. Journal is the radius of the through passage. Rebuild at journal 10..20 and bolts 4..7. "
        "Sleeve is a plain tube wall 3, Z=-18..18. Housing spans Z=-16..16 with continuous through bore, nominal radial sliding gap 0.20 (allow +/-0.015 on each radius for 0.16..0.24 range), >=4 mm solid radial stock around bore throughout. "
        "Housing has bottom mounting flange Z=-16..-8, bolts evenly spaced through holes R3.5 on pitch radius 38 starting +X. Keep 4 mm full annular stock around each and R7.5 clear above each for tool access. "
        "Stay inside X,Y +/-48. Choose original relieved or stepped housing geometry, minimize housing volume below 92000 mm3. No installation transforms or extra parts."
    )
    return (
        brief,
        vehicle_pilot.AUTHOR,
        {"journal": r, "bolts": n},
        {"journal": 20 - i if i != 5 else 18, "bolts": n + 1},
    )


def wire(family, i):
    brief, instructions, _, _ = task(family, i)
    body = grid_pilot._generation_body({"public": {"brief": brief}})
    body.update(
        instructions=instructions,
        max_output_tokens=4096,
        metadata={"data_gen_request": key([SCHEMA, family, i, brief, instructions])},
    )
    return body


def plan():
    return {
        "schema": SCHEMA,
        "limits": LIMITS,
        "rounds": ROUNDS,
        "score": "Unweighted first-pass count meeting all checks at nominal AND private edit; no rescue or replacement. Report nominal and replay separately.",
        "cases": [
            {
                "family": f,
                "round": i,
                "wire": key(wire(f, i)),
                "nominal": task(f, i)[2],
                "edit": task(f, i)[3],
            }
            for i in range(ROUNDS)
            for f in FAMILIES
        ],
    }


def batch(frozen, i):
    return {"campaign": key(frozen), "round": i, "limits": LIMITS}


def submit(book, family, i, seen):
    body = wire(family, i)
    start = time.monotonic()
    reply, entry = astra_pilot.metered(book, family, i, body, "author")
    if entry["provider_id"] in seen or entry["preflight"] != entry["input"]:
        raise ledger.Halt("duplicate receipt or input mismatch")
    seen.add(entry["provider_id"])
    entry["elapsed_ms"] = round((time.monotonic() - start) * 1000)
    try:
        answer = responses.message_json(reply)
        privacy.check_payload(answer)
    except (ValueError, TypeError, ledger.Halt, RecursionError):
        answer = None
    entry["answer"] = answer
    ledger.checkpoint(book.path, book.state)


def run(root, *, consent, cents, expected):
    frozen = plan()
    if (
        consent is not True
        or type(cents) is not int
        or cents != 1536
        or expected != key(frozen)
        or root.resolve().is_relative_to(ROOT)
        or len(frozen["cases"]) != 60
        or len({r["wire"] for r in frozen["cases"]}) != 60
        or LIMITS["micro_usd"] * ROUNDS != cents * 10000
    ):
        raise ValueError(
            "require explicit synthetic approval, external new root and frozen plan"
        )
    root.mkdir(mode=0o700)
    ledger.durable(root / "plan.json", frozen)
    seen = set()
    calls = []
    for i in range(ROUNDS):
        with ledger.session(root / str(i), batch(frozen, i)) as book:
            for family in FAMILIES:
                submit(book, family, i, seen)
                calls.append(book.state["calls"][-1])
                print(json.dumps(ledger.totals(calls)), flush=True)
            book.state["result"] = key(book.state["calls"])
            ledger.checkpoint(book.path, book.state)
    return ledger.totals(calls)


def restore(root, i, seen):
    recipes.private(root)
    recipes.private(root / str(i))
    frozen = plan()
    state = ledger.restore(root / str(i) / "ledger.json")
    calls = state["calls"]
    if (
        key(loads(critic._artifact(root, "plan.json"))) != key(frozen)
        or state["plan"] != key(batch(frozen, i))
        or state["limits"] != LIMITS
        or state["result"] != key(calls)
        or len(calls) != len(FAMILIES)
    ):
        raise ValueError("incomplete or changed round")
    for f, entry in zip(FAMILIES, calls, strict=True):
        astra_pilot._verify_call(entry, wire(f, i), [f, i], "author")
        if entry["provider_id"] in seen:
            raise ValueError("duplicate receipt")
        seen.add(entry["provider_id"])
    return calls


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    parser.add_argument("--expected", required=True)
    args = parser.parse_args()
    run(
        args.root,
        consent=args.send_synthetic,
        cents=args.approve_cents,
        expected=args.expected,
    )
