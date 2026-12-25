"""One measured flange-access brief per original cross-drive, without retries."""

import argparse
import json
from pathlib import Path

from data_gen import ledger, privacy, responses
from data_gen.cad import critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, coupling_pilot, flange_access, grid_pilot
from .vehicle_checks import require

SCHEMA = "flange-service/1"
ACCESS = "eb7e615f406cc00dc063518b859afbf3a76220db19abcab3d3f568b4ee08d9cf"
LIMITS = dict(coupling_pilot.LIMITS)
PROMPT = (
    "Redesign only the mounting flange of this synthetic shaft coupling and size its annular mating plate. "
    "Return only one JSON object with five numeric keys: holes, phase, flange, thick, plate. Units mm and degrees. "
    "holes integer 3..6 equally spaced 4.5 diameter holes, matching both flanges on unchanged PCD. phase integer 0..359 from +X toward +Y for first hole. "
    "flange is shared outside diameter, PCD+12 to PCD+16. thick is top flange thickness 4..8, plate is mating plate thickness 6..10. Flange diameter and both thicknesses on 0.5 grid. "
    "Either change the hole count or rotate the pattern to physically different locations from original phase 0. "
    "M4x20 hex screws through both flanges with two 0.8 washers and one 3.2 nut per station. Require tip projection 0.7..2.1 beyond nut over +/-0.38 total stack error. "
    "Keep all other geometry fixed. Check both original height and height minus 2. Require height-2-end-max(head/2,pin/2+wire/2)-thick >=2. "
    "At every hole keep a vertical straight socket path of radius 5.55 from above AND below with pin and wire still installed. "
    "Shaft on Z; cylindrical barrel OD hub. At z=height-end transverse pin centered along X from -hub/2-0.25 to hub/2+wire/2+0.5+tail, with head extending cap further in negative X. "
    "Bent keeper is at x=hub/2+wire/2+0.5 spanning y=+/-(pin/2+2.5*wire+0.6). Diameters pin, head, wire. "
    "Feedback lists original blocked stations, interfering parts and overlap volumes at nominal and shortened heights. Even a clear original needs a new pattern. "
    "Maximize tool clearance first; then prefer fewer fasteners and lower mass. Do not change the pin or keeper, even if their prior test failed. No text or code."
)


def brief(i, answer, rows):
    d, torque, axial, pcd = coupling_pilot.LOADS[i % 4]
    public = {
        "shaft": d,
        "torque_nm": torque,
        "axial_n": axial,
        "PCD": pcd,
        "original": {
            k: answer[k]
            for k in (
                "holes",
                "flange",
                "thick",
                "height",
                "end",
                "hub",
                "head",
                "cap",
                "pin",
                "tail",
                "wire",
            )
        },
        "blocked": {
            k: [
                [r["index"], r["side"], r["part"], round(r["overlap_mm3"], 5)]
                for r in v["blocked"]
            ]
            for k, v in rows.items()
        },
    }
    body = grid_pilot._generation_body({"public": public})
    body.update(
        instructions=PROMPT,
        max_output_tokens=LIMITS["max_output"],
        metadata={"data_gen_request": key([SCHEMA, i, PROMPT, public])},
    )
    return body


def prepare(campaign, margin, access):
    calls, _, _ = flange_access.parents(campaign, margin)
    recipes.private(access)
    summary = loads(critic._artifact(access, "summary.json"))
    require(key(summary) == ACCESS, "unexpected access screen")
    jobs = []
    for i, entry in enumerate(calls):
        rows = {}
        for label in ("nominal", "short"):
            name = f"{i:02}-{label}"
            row = loads(critic._artifact(access, name + ".json"))
            require(
                key(row) == summary["cases"][name], "unexpected original tool evidence"
            )
            rows[label] = row
        jobs.append(brief(i, entry["answer"], rows))
    frozen = {
        "schema": SCHEMA,
        "review": flange_access.REVIEW,
        "margin": flange_access.MARGIN,
        "access": ACCESS,
        "limits": LIMITS,
        "tranches": 4,
        "wires": [key(body) for body in jobs],
        "criteria": PROMPT,
        "radius": flange_access.RADIUS,
        "projection_error": 0.38,
        "screen": "Both heights. Inherit every cross-drive gate including keeper play. Require seated hardware, measured bores and zero blocked tool corridors. Smooth envelopes only. No replacements.",
        "manufacturing_qualified": False,
    }
    return jobs, frozen


def run(campaign, margin, access, output, *, consent, cents, expected):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 410
        or any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, campaign, margin, access)
        )
    ):
        raise ValueError("require explicit synthetic approval and new external output")
    jobs, frozen = prepare(campaign, margin, access)
    require(
        expected == key(frozen)
        and len(jobs) == len(set(frozen["wires"])) == 16
        and 4 * LIMITS["micro_usd"] <= cents * 10000,
        "unexpected plan",
    )
    output.mkdir(mode=0o700)
    ledger.durable(output / "plan.json", frozen)
    seen = set()
    calls = []
    for t in range(4):
        with ledger.session(output / str(t), coupling_pilot.tranche(frozen, t)) as book:
            for i in range(4 * t, 4 * t + 4):
                body = jobs[i]
                require(key(body) == frozen["wires"][i], "changed brief")
                reply, entry = astra_pilot.metered(book, "flange", i, body, "author")
                if entry["provider_id"] in seen or entry["preflight"] != entry["input"]:
                    raise ledger.Halt("duplicate receipt or input mismatch")
                seen.add(entry["provider_id"])
                try:
                    answer = responses.message_json(reply)
                    privacy.check_payload(answer)
                except (ValueError, TypeError, ledger.Halt, RecursionError):
                    answer = None
                entry["answer"] = answer
                ledger.checkpoint(book.path, book.state)
                calls.append(entry)
                print(json.dumps(ledger.totals(calls)), flush=True)
            book.state["result"] = key(book.state["calls"])
            ledger.checkpoint(book.path, book.state)
    return ledger.totals(calls)


def restore(campaign, margin, access, output):
    jobs, frozen = prepare(campaign, margin, access)
    recipes.private(output)
    require(
        key(loads(critic._artifact(output, "plan.json"))) == key(frozen),
        "changed flange plan",
    )
    calls = []
    for t in range(4):
        folder = output / str(t)
        recipes.private(folder)
        state = ledger.restore(folder / "ledger.json")
        batch = state["calls"]
        require(
            state["plan"] == key(coupling_pilot.tranche(frozen, t))
            and state["limits"] == LIMITS
            and len(batch) == 4
            and key(batch) == state["result"]
            and ledger.totals(batch)["micro_usd"] <= LIMITS["micro_usd"],
            "incomplete tranche",
        )
        for i, entry in enumerate(batch, start=4 * t):
            astra_pilot._verify_call(entry, jobs[i], ["flange", i], "author")
            calls.append(entry)
    require(len({c["provider_id"] for c in calls}) == 16, "duplicate flange receipt")
    return calls


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("campaign", "margin", "access", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--send-synthetic", dest="consent", action="store_true")
    parser.add_argument("--approve-cents", dest="cents", type=int)
    parser.add_argument("--expected", required=True)
    run(**vars(parser.parse_args()))
