"""Open architecture selection for a synthetic reciprocating inspection probe."""

import argparse
import json
from pathlib import Path

from data_gen.cad import critic
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot, mount_concepts

SELECTION = "1dab8fb67d7dc8a5ae98a5010e87f6dd4ad70f9caae47a617c4341fe8db57b22"
KINDS = ("yoke", "disk", "link")
COMMON = (
    "Dimension the selected proposal only using the following reviewed plate schema. Return JSON with exactly the requested numeric fields in mm, 0.05 mm grid. "
    "All bores through Z. Two custom moving parts per design, no additional cuts. Input pin hardware and guides ideal. "
    "The existing carriage supplies a clamp or pin at your output hole. Bore radius 1.5 for output. All thicknesses 4..8, input member Z=0..t. "
    "First respect all hard limits including minimum 1.5 mm web (hole-to-hole and hole-to-edge), then minimize combined net volume. "
    "Include independent +/-0.05 error on throw e and +/-0.05 on link spacing L if present for kinematics, web, engagement and package. All other dimensions exact. "
    "Pitch e is 5..7. Half-turn timing uses ideal centered joints. Keep every component inside the envelope for all angles, not only travel endpoints. "
)
BAR = (
    "Input crank flat rectangular bar in local XY: X=-W/2..e+W/2, Y=+/-W/2, W=6..14. "
    "Input bore R2 at origin; crank pin bore R1 at (e,0). The second plate is above the crank, Z=t+1..t+1+u. "
)
SCHEMAS = (
    BAR
    + 'Return {"e":...,"W":...,"t":...,"u":...,"a":...,"b":...,"H":...,"p":...,"s":...}. '
    "Yoke plate X=-a..b (a 2..10, b 6..30), Y=+/-H (7..20), translates in X centered on the crank pin X. "
    "Cut a Y slot centered at local origin, radius 1.55 with end arc centers Y=+/-s (s 5..12). Purchased R1.5 roller on crank pin. "
    "Require roller center inside straight span with >=0.25 spare each end. Include +/-0.05 X play at each stroke end in addition to throw error. "
    "Output hole at (p,0), p=4..26 on right of slot.",
    (
        'Return {"e":...,"R":...,"t":...,"u":...,"b":...,"H":...,"p":...}. '
        "Cam disk radius R=8..17 with center (e,0) initially, bore R2 at origin. Follower rectangular shoe X=0..b (b 5..25), Y=+/-H (5..18), Z=0..u. "
        "The flat vertical left edge translates against the rightmost disk point. Require contact at least 0.5 inside both Y ends and >=4 axial overlap. "
        "Output hole at (p,0), p=2..20. Spring supplied."
    ),
    BAR + 'Return {"e":...,"W":...,"t":...,"u":...,"L":...,"B":...}. '
    "Rod flat rectangular bar width B=5..12, X=-B/2..L+B/2, Y=+/-B/2, pin bore R1 at origin, output hole at (L,0). "
    "Output pin runs on world Y=0 to right. L=10..55. Maximum absolute rod angle to X is 25 degrees. "
    "For package use conservative XY bounds: rod pivot segment inside X=-e..L+e and Y=+/-e expanded on all sides by B/sqrt(2).",
)

GOAL = (
    "Convert continuous constant-speed rotation about world Z at XY=(0,0) into one out-and-back cycle of an inspection probe per turn. "
    "Probe carriage translates parallel to X on a supplied linear guide, no rotation. Stroke 12 +/-0.25 mm. Each half-stroke takes 180 +/-3 degrees of input. "
    "Output attachment and guide location are adjustable. The drive may push against an existing return spring. "
    "All custom moving solids must stay within X=-24..65, Y=-24..24, Z=0..16 mm throughout operation. "
    "Use flat machined plates or disks 4..8 mm thick with vertical through cuts, round holes and straight slots. "
    "Input shaft radius 2 mm. Keep at least 1.5 mm web. Purchased guide, spring, pins and bearings are idealized. "
    "Minimize total finished custom moving volume; break ties by fewer custom moving parts. No force or strength claims."
)
PROMPT = (
    "Invent three mechanically distinct solutions. Choose independently; no candidate menu. "
    'Return only JSON {"concepts":[{"name":"...","mechanism":"...","tradeoff":"..."},...],"preferred":0}. '
    "Preferred is a zero-based index. State which custom pieces move, their joints, how input drives output, "
    "and the main risk. Do not merely vary dimensions. Use plain English, under 600 characters per field, no CAD or dimensions yet."
)


def jobs():
    wire = grid_pilot._generation_body({"public": {"goal": GOAL}})
    wire.update(
        instructions=PROMPT,
        max_output_tokens=2048,
        metadata={"data_gen_request": key(["probe-concepts/1", GOAL, PROMPT])},
    )
    return [("concepts", 0, wire)]


def plan():
    return {
        "schema": "probe-concepts/1",
        "goal": GOAL,
        "wires": [key(w) for _, _, w in jobs()],
        "rule": "Preserve all three proposals. Rank only supported drawings satisfying full-turn stroke, timing, envelope, web and interface checks with editable STEP replay. Ascending moving volume, then custom piece count. Unsupported is not infeasible.",
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 1,
            "tokens": 4096,
            "max_output": 2048,
            "micro_usd": 160000,
        },
    }


def run(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 16
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError(
            "explicit 16 cent synthetic campaign and external directory required"
        )
    return mount_concepts._collect(root, plan(), jobs())


def selection(root):
    (answer,) = mount_concepts._restore(root, plan(), jobs())
    return mount_concepts.validate(answer)


def drawing_jobs(root):
    value = selection(root)
    if key(value) != SELECTION:
        raise ValueError("unreviewed probe proposals")
    result = []
    for i, entry in enumerate(value["concepts"]):
        data = {"goal": GOAL, "proposal": entry}
        wire = grid_pilot._generation_body({"public": data})
        prompt = COMMON + SCHEMAS[i]
        wire.update(
            instructions=prompt,
            max_output_tokens=4096,
            metadata={"data_gen_request": key(["probe-drawing/1", data, prompt])},
        )
        result.append((KINDS[i], i, wire))
    return result


def drawing_plan(batch):
    return {
        "schema": "probe-drawing/1",
        "selection": SELECTION,
        "wires": [key(w) for _, _, w in batch],
        "rule": plan()["rule"],
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 3,
            "tokens": 3 * 6144,
            "max_output": 4096,
            "micro_usd": 770000,
        },
    }


def draw(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 77
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 77 cent drawing campaign required")
    batch = drawing_jobs(root)
    return mount_concepts._collect(root / "drawings", drawing_plan(batch), batch)


def drawings(root):
    batch = drawing_jobs(root)
    return mount_concepts._restore(root / "drawings", drawing_plan(batch), batch)


def margin_jobs(root):
    answers = drawings(root)
    score = loads(critic._artifact(root, "verification/score.json"))
    if (
        key(answers)
        != "7aa5779156805aa8611fa470a934dcded677cf16eaadeea5e86af40da1b64ade"
        or key(score)
        != "a3d7fa53b74345a5395cbaaa4ef5a226b648603112bbca666ef835e0e976cf63"
    ):
        raise ValueError("unreviewed drawing or measurements")
    result = []
    for kind, i, wire in drawing_jobs(root):
        data = {
            "previous": answers[i],
            "measured_limits": score["rows"][kind]["limits"],
        }
        wire["input"] += "\n" + json.dumps(data, sort_keys=True)
        wire["instructions"] += (
            " Revise the previous drawing against these stricter limits, replacing the earlier limits where applicable. "
            "Keep the same architecture and field schema. Return the entire new JSON. "
            "Require minimum 1.8 mm web everywhere including after independent errors. "
            "If present: slot straight span spare >=0.6 each end; flat follower edge contact spare >=1.0 each end; rod angle <=22 degrees. "
            "Other constraints unchanged. Minimize volume subject to these margins."
        )
        wire["metadata"] = {
            "data_gen_request": key(
                ["probe-margin/1", wire["input"], wire["instructions"]]
            )
        }
        result.append((kind, i, wire))
    return result


def margin_plan(batch):
    return {
        **drawing_plan(batch),
        "schema": "probe-margin/1",
        "rule": plan()["rule"]
        + " Revised web 1.8; yoke spare 0.6; disk edge 1.0; link angle 22.",
    }


def revise(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 77
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 77 cent revision required")
    batch = margin_jobs(root)
    return mount_concepts._collect(root / "margin", margin_plan(batch), batch)


def revisions(root):
    batch = margin_jobs(root)
    return mount_concepts._restore(root / "margin", margin_plan(batch), batch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("run", "inspect", "draw", "drawings", "revise")
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    if args.action == "run":
        result = run(args.root, consent=args.send_synthetic, cents=args.approve_cents)
    elif args.action == "draw":
        result = draw(args.root, consent=args.send_synthetic, cents=args.approve_cents)
    elif args.action == "drawings":
        result = drawings(args.root)
    elif args.action == "revise":
        result = revise(
            args.root, consent=args.send_synthetic, cents=args.approve_cents
        )
    else:
        result = selection(args.root)
    print(json.dumps(result))
