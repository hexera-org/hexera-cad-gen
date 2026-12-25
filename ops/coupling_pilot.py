"""Single-use, four-tranche synthetic Astra cross-drive sizing experiment."""

import argparse
import json
from pathlib import Path

from data_gen import ledger, privacy, responses
from data_gen.cad import critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot
from .vehicle_checks import require

SCHEMA = "positive-drive/1"
LIMITS = {
    **astra_pilot.LIMITS,
    "calls": 4,
    "tokens": 4 * 6144,
    "max_output": 4096,
    "micro_usd": 1_024_000,
}
LOADS = ((12, 2.4, 200, 36), (14, 5, 350, 40), (16, 9, 500, 46), (18, 14, 700, 50))
GOALS = (
    "Minimize total mass with effective load margin.",
    "Prioritize low backlash and simple drilling.",
    "Maximize fatigue-independent static bending reserve within the envelope.",
    "Minimize radial packaging, maintain generous axial edge stock.",
)
INSTRUCTIONS = (
    "Size a serviceable bench drive coupling. Return only a JSON object of numbers, all lengths in mm. No prose. "
    "Fixed architecture: solid round input shaft on Z, cylindrical hub with lower integral output flange at z=0, transverse headed pin on X through BOTH hub walls and shaft at z=height-end, bent wire keeper through pin along Y. "
    "You choose all fields: hub (barrel outside DIAMETER), height (total including flange), flange (outside DIAMETER), thick (flange thickness), holes (integer 3..6 equally spaced plain 4.5 diameter bolt holes on supplied PCD), pin (cross-pin DIAMETER), end (pin center below top), head (head DIAMETER), cap (head thickness), wire (keeper DIAMETER), tail (pin end distance beyond keeper center), radial (radial shaft fit gap), drill (radial pin fit gap). No other keys. "
    "Choose integer diameters for pin and hub. Other large dims in 0.5 steps. Wire in [0.8,1,1.2,1.5]. Both gaps in [0.04,0.05,0.06] (radius, not diameter). "
    "Bounds: shaft+8 <= hub <= PCD-10; 24<=height<=42; PCD+10<=flange<=PCD+16; 4<=thick<=8; 4<=pin<=shaft/2; 6<=end<=16; pin+3<=head<=pin+7; 2<=cap<=5; 3<=tail<=6. Wire <=pin/4. "
    "Barrel wall >=4 after bore. Cross-hole edge to top >=3.5, head and keeper must clear flange axially by >=2 even if height reduced 2. Keeper center is hub/2+wire/2+0.5 from axis, keeper hole diameter wire+0.2. "
    "Both radial fits must stay 0.01..0.09 after +/-0.025 combined error. Target low centered lost motion: 2*asin(2*(drill+0.025)/(shaft/2-0.025)) <= 3.5 degrees. "
    "At simultaneous reversing torque T (N mm) and axial load A (N), assume factor 1.5 and equal sharing between hub walls. Per-side force F=1.5*hypot(T/(shaft*0.8), A/2). "
    "Screen pin bending 32*F*(hub/4)/(pi*pin^3), shear 4*F/(pi*pin^2), combined sqrt(bending^2+3*shear^2) <=240 MPa. Bearing F/(pin*wall)<=80 MPa. Shaft torsion with 3x hole penalty 3*16*1.5*T/(pi*shaft^3)<=100 MPa. Allow 0.05 mm loss of pin diameter. "
    "Assume synthetic steel and aluminum for screening only. No external sources. Apply the objective after meeting constraints."
)


def wire(i):
    d, torque, axial, pcd = LOADS[i % 4]
    public = {
        "shaft": d,
        "torque_N_mm": round(torque * 1000),
        "axial_N": axial,
        "PCD": pcd,
        "objective": GOALS[i // 4],
    }
    body = grid_pilot._generation_body({"public": public})
    body.update(
        instructions=INSTRUCTIONS,
        max_output_tokens=4096,
        metadata={"data_gen_request": key([SCHEMA, i, INSTRUCTIONS, public])},
    )
    return body


def plan():
    return {
        "schema": SCHEMA,
        "tranches": 4,
        "limits": LIMITS,
        "wires": [key(wire(i)) for i in range(16)],
        "loads": LOADS,
        "height_changes_mm": [0, -2],
        "policy": INSTRUCTIONS,
        "test": "Both heights. Original numeric contract and static screens, assembly STEP binding, through insertion, both signs of twist and pullout, head, keeper and bend obstruction. Unverified is not a pass. No repairs.",
        "controls": {
            "shaft_rotation_deg": 3,
            "shaft_pull_mm": 0.5,
            "pin_walk_mm": 1.25,
            "keeper_walk_pin_diameters": 0.85,
            "minimum_intersection_mm3": 0.0001,
            "swept_gauge_allowance_mm": 0.01,
        },
        "manufacturing_qualified": False,
    }


def tranche(frozen, index):
    return {"study": key(frozen), "index": index, "limits": LIMITS}


def run(output, *, consent, cents, expected):
    frozen = plan()
    if (
        consent is not True
        or type(cents) is not int
        or cents != 410
        or expected != key(frozen)
        or output.resolve().is_relative_to(ROOT)
        or len(set(frozen["wires"])) != 16
        or 4 * LIMITS["micro_usd"] > cents * 10000
    ):
        raise ValueError(
            "require approved frozen 16-case synthetic study and external directory"
        )
    output.mkdir(mode=0o700)
    ledger.durable(output / "plan.json", frozen)
    seen = set()
    calls = []
    for t in range(4):
        with ledger.session(output / str(t), tranche(frozen, t)) as book:
            for i in range(4 * t, 4 * t + 4):
                body = wire(i)
                require(key(body) == frozen["wires"][i], "changed brief")
                reply, entry = astra_pilot.metered(book, "coupling", i, body, "author")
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


def restore(output):
    recipes.private(output)
    frozen = plan()
    require(
        key(loads(critic._artifact(output, "plan.json"))) == key(frozen),
        "changed coupling plan",
    )
    calls = []
    for t in range(4):
        folder = output / str(t)
        recipes.private(folder)
        state = ledger.restore(folder / "ledger.json")
        batch = state["calls"]
        require(
            state["plan"] == key(tranche(frozen, t))
            and state["limits"] == LIMITS
            and len(batch) == 4
            and key(batch) == state["result"]
            and ledger.totals(batch)["micro_usd"] <= LIMITS["micro_usd"],
            "incomplete tranche",
        )
        for i, entry in enumerate(batch, start=4 * t):
            astra_pilot._verify_call(entry, wire(i), ["coupling", i], "author")
            calls.append(entry)
    require(len({c["provider_id"] for c in calls}) == 16, "duplicate coupling receipt")
    return calls


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--send-synthetic", dest="consent", action="store_true")
    parser.add_argument("--approve-cents", dest="cents", type=int)
    parser.add_argument("--expected", required=True)
    run(**vars(parser.parse_args()))
