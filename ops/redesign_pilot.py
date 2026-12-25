"""One-shot synthetic arm redesign. No CAD, author feedback loop or retries."""

import argparse
import json
from copy import deepcopy
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

from data_gen import ledger, privacy, responses
from data_gen.cad import critic, recipes
from data_gen.isolation import ROOT
from data_gen.program import number
from data_gen.strict import key, loads

from . import astra_pilot, drive_loads, grid_pilot
from .vehicle_checks import require

SCHEMA = "load-redesign/1"
PARENTS = {
    4: "1b50a9b2d56f76a250ab652fc697189f26db9616fba48191877b3bb8023123aa",
    7: "9281f702eeabf093557feefefc6cc4b8ea814a7196d1a72c922ebaa3076e21bd",
}
SCALE = "f8947957dcb374bf03ef4e537895e9c274d981103d3392084f20cbf457a321ec"
SCREENS = {
    "refined": "8a03ed549f08ea6f5b6ebbd2be730ec99de2858049f2316b1a1d308e275671be",
    "near": "a9ffc770e212bf50ec5dec4a4aed8699125e38b9dddfdedd4f1c678b180cb90f",
}
TARGET = 120
MASS_RATIO = 1.06
POLICY = replace(
    drive_loads.POLICY, forces_n=(100, TARGET, 200), stations=65, intervals=400
)
STYLES = (
    "Choose a simple uniform-width web, minimizing additional mass.",
    "Design a tapered web to put stock where the bending moment demands it. Minimize added mass.",
    "Use a low-complexity profile with generous stress reserve and low compliance.",
    "Choose your own profile. Seek the lightest robust solution without excessive transitions.",
)
LIMITS = {
    **astra_pilot.LIMITS,
    "calls": 8,
    "max_output": 2048,
    "tokens": 8 * 4096,
    "micro_usd": 1_230_000,
}
PROMPT = (
    'Repair both failing arms of one synthetic planar control drive. Return JSON only: {"stations":[[y,width],...]} in mm. '
    "You author the complete symmetric web outline shared by the lever and horn. Width is full width centered on the pivot line. "
    "Use 2 to 8 stations ascending from y=0 at the fixed pivot to y=arm at the moving pivot, endpoints required. "
    "Spacing >=2 mm. Values on a 0.1 mm grid. Linear interpolation. No redundant collinear stations. "
    "Never remove material: original width <= each width <= 7 mm. Only the two webs change. Circular bosses, bores, rod, pins and horizontal output tab are preserved. "
    "Goal: sustain reversing 120 N tangential load at the 20 mm output arm through +/-25 degrees, both pitches and both measurement grids. "
    "All original geometry, motion and clearance checks must pass. Minimize added moving mass, hard limit +6 percent per configuration. "
    "The included peak stresses are unfactored at 100 N. Maximum permissible unfactored stress is 160 MPa (240 MPa divided by 1.5). "
    "Web thickness t=4 mm. At y, worst combined normal stress in MPa for load F is (F*20/arm)*(tan(25 degrees)/(t*width)+6*(arm-y)/(t*width^2)). "
    "Check every y between 5.5 and arm-5.5, especially transitions. Arms have identical demands. Plate density 0.0027 g/mm3. "
    "Added area per web times thickness times density times two bounds the added mass; retained bosses can reduce it. "
    "No prose, scripts or other changes."
)


def sources(campaign, loads_root):
    parents = {}
    for tag, folder, case, answer in drive_loads.inputs(campaign, SCALE):
        i, label = tag.split("-")
        i = int(i)
        if i not in PARENTS:
            continue
        require(
            key(answer) == PARENTS[i] and case["status"] == "pass",
            "unexpected source design",
        )
        record = parents.setdefault(i, {"recipe": answer, "settings": {}})
        grids = {}
        for grid, digest in SCREENS.items():
            root = loads_root / grid
            recipes.private(root)
            summary = loads(critic._artifact(root, "summary.json"))
            require(
                key(summary) == digest and summary["parent_id"] == SCALE,
                "unexpected load summary",
            )
            row = loads(critic._artifact(root, tag + ".json"))
            require(
                key(row) == summary["cases"][tag]
                and row["product_id"] == case["product_id"]
                and row["screen_limit_n"] < 100,
                "unexpected load evidence",
            )
            grids[grid] = row
        record["settings"][label] = {"folder": folder, "case": case, "grids": grids}
    require(
        set(parents) == set(PARENTS)
        and all(set(p["settings"]) == {"nominal", "edit"} for p in parents.values()),
        "incomplete sources",
    )
    return parents


def wire(parent, i, style):
    dims = parent["recipe"]["dimensions"]
    public = {
        "arm": dims["arm"],
        "width": dims["web_width"],
        "boss_radius": dims["boss_radius"],
        "objective": STYLES[style],
        "measurements": [],
    }
    for setting in ("nominal", "edit"):
        rows = parent["settings"][setting]["grids"]
        near = rows["near"]
        public["measurements"].append(
            {
                "pitch_mm": round(near["metrics"]["lengths_mm"][3], 3),
                "moving_g": round(near["moving_mass_g"], 5),
                "grids": [
                    {
                        "start_mm": inset,
                        "peak_arm_mpa": round(
                            max(
                                rows[g]["critical"][k]["mpa_per_n"]
                                for k in ("lever_normal", "horn_normal")
                            )
                            * 100,
                            4,
                        ),
                    }
                    for g, inset in [("refined", 6), ("near", 5.5)]
                ],
            }
        )
    privacy.check_payload(public)
    body = grid_pilot._generation_body({"public": public})
    body.update(
        instructions=PROMPT,
        max_output_tokens=2048,
        metadata={"data_gen_request": key([SCHEMA, i, style, PROMPT, public])},
    )
    return body


def prepare(campaign, loads_root):
    parents = sources(campaign, loads_root)
    jobs = [
        (i, style, wire(parents[i], i, style)) for style in range(4) for i in PARENTS
    ]
    frozen = {
        "schema": SCHEMA,
        "parents": list(PARENTS.values()),
        "scale": SCALE,
        "screens": SCREENS,
        "limits": LIMITS,
        "wires": [key(body) for _, _, body in jobs],
        "target_n": TARGET,
        "mass_ratio": MASS_RATIO,
        "checks": [drive_loads.load_plan(POLICY, inset=z) for z in (6, 5.5)],
        "gate": "One attempt per brief. Both settings, geometry, add-only STEP, two load grids and continuous symmetric-web stress. No repairs.",
        "rank": "Only eligible pairs. Minimize worst added moving mass in grams, then maximize worst threshold, then attempt number.",
    }
    return parents, jobs, frozen


def apply(recipe, answer):
    if not isinstance(answer, dict) or set(answer) != {"stations"}:
        raise ValueError("expected stations")
    rows = answer["stations"]
    if not isinstance(rows, list) or not 2 <= len(rows) <= 8:
        raise ValueError("invalid station count")
    dim = recipe["dimensions"]
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or any(abs(number(v) * 10 - round(v * 10)) > 1e-8 for v in row)
        ):
            raise ValueError("invalid station")
        if not dim["web_width"] <= row[1] <= 7:
            raise ValueError("width outside scope")
    if (
        rows[0][0] != 0
        or rows[-1][0] != dim["arm"]
        or any(b[0] - a[0] < 2 - 1e-8 for a, b in pairwise(rows))
    ):
        raise ValueError("invalid station spacing")
    for (a, u), (b, v), (c, w) in zip(rows, rows[1:], rows[2:]):
        if abs((b - a) * (w - v) - (c - b) * (v - u)) < 1e-8:
            raise ValueError("redundant station")
    changed = deepcopy(recipe)
    for name, x in [("lever", 0), ("horn", "$pitch")]:
        (part,) = [p for p in changed["parts"] if p["name"] == name]
        web = part["program"][0]
        require(
            web["id"] == name + "_web"
            and web["op"] == "add"
            and web["shape"][0] == "box",
            "unexpected original web",
        )
        z = web["shape"][3]
        points = [(w / 2, y) for y, w in rows] + [
            (-w / 2, y) for y, w in reversed(rows)
        ]
        web["shape"] = [
            "profile",
            x,
            0,
            z,
            4,
            len(points),
            *(n for point in points for n in point),
        ]
    return changed


def run(campaign, loads_root, output, *, consent, cents, expected):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 123
        or any(
            output.resolve().is_relative_to(p.resolve())
            for p in (ROOT, campaign, loads_root)
        )
    ):
        raise ValueError("require external output and explicit 123-cent approval")
    _, jobs, frozen = prepare(campaign, loads_root)
    require(
        expected == key(frozen)
        and len(jobs) == len(set(frozen["wires"])) == 8
        and frozen["limits"]["micro_usd"] == cents * 10000,
        "unexpected redesign plan",
    )
    with ledger.session(output, frozen) as book:
        ledger.durable(output / "plan.json", frozen)
        for i, style, body in jobs:
            reply, entry = astra_pilot.metered(
                book, f"drive_{i}", style, body, "author"
            )
            if entry["preflight"] != entry["input"]:
                raise ledger.Halt("input usage mismatch")
            try:
                answer = responses.message_json(reply)
                privacy.check_payload(answer)
            except (TypeError, ValueError, ledger.Halt, RecursionError):
                answer = None
            entry["answer"] = answer
            ledger.checkpoint(book.path, book.state)
            print(json.dumps(book.usage()), flush=True)
        book.state["result"] = key(book.state["calls"])
        ledger.checkpoint(book.path, book.state)
        return book.usage()


def restore(campaign, loads_root, output):
    recipes.private(output)
    parents, jobs, frozen = prepare(campaign, loads_root)
    book = ledger.restore(output / "ledger.json")
    calls = book["calls"]
    require(
        key(loads(critic._artifact(output, "plan.json"))) == book["plan"] == key(frozen)
        and book["limits"] == LIMITS
        and book["result"] == key(calls)
        and len(calls) == len(jobs) == len({c["provider_id"] for c in calls}) == 8
        and ledger.totals(calls)["micro_usd"] <= LIMITS["micro_usd"],
        "changed redesign campaign",
    )
    for entry, (i, style, body) in zip(calls, jobs, strict=True):
        astra_pilot._verify_call(entry, body, [f"drive_{i}", style], "author")
    return parents, jobs, calls


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("campaign", "loads_root", "output"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    parser.add_argument("--expected", required=True)
    args = parser.parse_args()
    run(
        args.campaign,
        args.loads_root,
        args.output,
        consent=args.send_synthetic,
        cents=args.approve_cents,
        expected=args.expected,
    )
