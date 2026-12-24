"""One bounded competition: independent authoring, then optional measured repairs."""

import argparse
import json
from pathlib import Path

from data_gen import ledger, privacy, responses
from data_gen.cad import critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot

BRIEF = (
    "Design an editable self-contained aircraft aileron control drive cassette. Model ALL links, mounting base and four real pivot pins yourself. No supplied parts. Servo and flight surface external, represented by input shaft and output horn with attachment hole. "
    "Fixed +Z axes A=(0,0) and D=(pitch,0). Define dimension pitch=120 mm and regenerate at 132 via formulas, same recipe. Choose B,C, proportions, links, layers, pin assignments. "
    "Input -25 to +25 degrees must produce SAME SIGN output between 22 and 29 degrees magnitude at BOTH limits. No reversal. Acute rod transmission angles at both ends >=45 degrees throughout. "
    "Fit all parts throughout travel inside X=-30..pitch+42, Y=-62..62, Z=-18..18, including rotated neutral bounding boxes. All solid pairs >=0.1 mm apart even within groups. "
    "Exactly four custom solids, one per group: base (ground), lever (driver), rod (coupler), horn (rocker), plus four separate plain solid pins. Each pivot joins TWO distinct bored solids, no integral studs. Each pin R2.5..4 must project >=0.5 mm beyond both bearing lands, clearance 0.16..0.24 radial. Bore engagement >=4 mm per member. At least 2 mm uninterrupted annular stock around each through bore across member thickness. "
    "Base has additional R2.5 through mounting holes at (15,0) and (pitch-15,0). Horn has extra R3 through output hole at (pitch+20,0) at neutral. Same 2 mm stock rule there. Model neutral assembly in world coordinates. "
    "Minimize worst-case moving volume (all non-ground solids including their pins) plus a penalty for clearance-induced motion loss. No hardware retention, structure or load analysis. No scripts."
)
AUTHOR = (
    'Return ONE JSON object only {"dimensions":{"pitch":120,...},"parts":[...],"motion":{...}}. No comments. Dimension values are literal numbers. Every part is {"name":"...","bounds":[xmin,ymin,zmin,xmax,ymax,zmax],"program":[{"id":"...","op":"add","shape":[...]},...],"regions":[{"id":"core","expect":"material","shape":[...]}]}. '
    'Use unique lowercase snake_case identifiers, exact final bounds, one solid per part. First add, then add or cut; no redundant features. Include at least one small region gauge wholly inside finished material per part. Numbers in bounds, shapes or motion can be literals or strings "$pitch" or "=pitch-12" using bare dimension names, + - * / parentheses, sin and cos in degrees. '
    'Shapes: ["box",xmin,ymin,zmin,dx,dy,dz], ["z",x,y,z,length,radius] cylinder along +Z, ["ring_z",x,y,z,length,inner_radius,outer_radius], ["profile",0,0,z,depth,N,x1,y1,...,xN,yN] extrude implicitly closed CCW polygon in +Z, N=3..24, no duplicate or collinear turns. Each custom part a constant thickness plate with complete vertical cylindrical through bores. Shape the links, avoid unnecessary stock. '
    'Motion object EXACT fields {"kind":"fourbar","groups":{"ground":["base",...],"driver":["lever",...],"coupler":["rod",...],"rocker":["horn",...]},"limits_deg":[-25,25],"minimum_mm":0.1,"minimum_transmission_deg":45,"pivots":[...],"output":{"part":"horn","vertex_mm":[x,y,z],"minimum_deg":22,"maximum_deg":29}}. '
    "Use a real sharp exterior vertex of the horn for measurement. Each of the eight parts belongs to exactly one group. Assign each pin to either adjacent group. Four pivots in order A base-lever, B lever-rod, C rod-horn, D horn-base. "
    'Each pivot {"shaft":"pin_name","xy_mm":[x,y],"radial_gap_mm":[0.16,0.24],"bearings":[["first_part",z_mid,4],["second_part",z_mid,4]]}. z_mid is the midplane of that plate, last number is minimum engagement. All four axes distinct. No extra fields. Keep output compact and under 4096 tokens.'
)
STYLES = (
    "Prioritize reducing moving material while meeting all constraints.",
    "Prioritize small reversal play and generous transmission margins; still minimize moving material.",
)
RULES = {
    "pitch": [120, 132],
    "envelope": [-30, -62, -18, "pitch+42", 62, 18],
    "stock_mm": 2,
    "pin_projection_mm": 0.5,
    "pin_radius_mm": [2.5, 4],
    "radial_gap_mm": [0.16, 0.24],
    "minimum_mm": 0.1,
    "minimum_engagement_mm": 4,
    "limits_deg": [-25, 25],
    "output_deg": [22, 29],
    "transmission_deg": 45,
    "score": "Only complete passes at both settings. Minimize maximum over settings of non-ground volume mm3 plus 10000 times sum of four joint clearance proxies in degrees. Each proxy is peak-to-peak 4 asin(sum radial gaps / (2 * adjacent lever length)), using AB for A,B and CD for C,D. Not loaded backlash. Tie by case index.",
    "gate": "Unchanged authored geometry. Exact roles, pins, lands and mounting/output interfaces, annular stock, swept envelope from rotated neutral boxes, signed output, full clearance, closure, journal engagement, STEP history and replay. No topology substitution.",
    "corrections": "One per failed case only after both submissions settle. Synthetic numeric measurements or bounded schema diagnostics. No retries. No corrections for passes or uncertain calls.",
}


def wire(index):
    public = {"brief": BRIEF, "priority": STYLES[index]}
    instructions = AUTHOR
    privacy.check_payload(public)
    body = grid_pilot._generation_body({"public": public})
    body.update(
        instructions=instructions,
        max_output_tokens=4096,
        metadata={
            "data_gen_request": key(["autodrive/1", index, public, instructions])
        },
    )
    return body


def plan():
    return {
        "schema": "autodrive/1",
        "rules": RULES,
        "wires": [key(wire(i)) for i in range(2)],
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 4,
            "max_output": 4096,
            "micro_usd": 1040000,
            "tokens": 24576,
        },
    }


def _authorize(root, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 104
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit external 104-cent campaign approval required")


def _submit(book, i, correction=None):
    if (
        type(i) is not int
        or i not in (0, 1)
        or (correction is None and len(book.state["calls"]) != i)
    ):
        raise ledger.Halt("invalid dispatch order")
    body = wire(i) if correction is None else correction
    reply, entry = astra_pilot.metered(
        book, "design" if correction is None else "correction", i, body, "author"
    )
    try:
        answer = responses.message_json(reply)
        privacy.check_payload(answer)
    except (ValueError, TypeError, ledger.Halt, RecursionError):
        answer = None
    entry["answer"] = answer
    ledger.checkpoint(book.path, book.state)


def run(root, *, consent, cents):
    _authorize(root, consent, cents)
    frozen = plan()
    with ledger.session(root, frozen) as book:
        ledger.durable(root / "plan.json", frozen)
        for i in range(2):
            _submit(book, i)
        book.state["result"] = {"initial_id": key(book.state["calls"])}
        ledger.checkpoint(book.path, book.state)
        return book.usage()


def initial(root):
    recipes.private(root)
    state = ledger.restore(root / "ledger.json")
    calls = state["calls"]
    if (
        state["plan"] != key(plan())
        or key(loads(critic._artifact(root, "plan.json"))) != state["plan"]
        or state["limits"] != plan()["limits"]
        or len(calls) not in (2, 3)
        or ledger.totals(calls)["unknown"]
        or not state["result"]
        or state["result"].get("initial_id") != key(calls[:2])
        or len({c["provider_id"] for c in calls}) != len(calls)
    ):
        raise ValueError("unbound or incomplete campaign")
    for i, entry in enumerate(calls[:2]):
        astra_pilot._verify_call(entry, wire(i), ["design", i], "author")
    return [entry["answer"] for entry in calls[:2]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.root, consent=args.send_synthetic, cents=args.approve_cents)
        )
    )
