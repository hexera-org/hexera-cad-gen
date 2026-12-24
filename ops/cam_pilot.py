"""Frozen sizing pilot for eccentric cams. A tangent constraint places the roller."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger
from data_gen.cad import cam, critic, history, recipes, session
from data_gen.isolation import ROOT
from data_gen.program import number
from data_gen.strict import key, loads

from . import astra_pilot, cam_envelope, grid_pilot, mount_concepts

CASES = (
    (0, [5.85, 6.15], 14, [9, 19]),
    (5, [7.85, 8.15], 25, [16, 28]),
    (-7, [9.8, 10.2], 29, [19, 33]),
)
FIELDS = ("cam_radius", "roller_radius", "eccentricity", "cam_width", "roller_width")
PROMPT = (
    "Size a circular eccentric cam and translating cylindrical roller. Return JSON only: "
    '{"cam_radius":R,"roller_radius":r,"eccentricity":e,"cam_width":w,"roller_width":t}. '
    "All measurements mm. Cam has through bore radius 3 at XY=(0,0), outer circle center initially (0,e). "
    "It rotates about Z through its bore. Roller has concentric bore radius 2. Roller center travels on a vertical line X=guide_x_mm, "
    "above the cam at external tangency; the CAD solver sets Y. Both parts are centered axially about Z=0. "
    "Over the entire revolution keep roller center Y within guide_y_mm, full peak-to-peak Y travel within stroke_mm, "
    "and absolute angle between the contact normal and +Y at most max_pressure_deg degrees. "
    "Respect minimum_web_mm between each bore and outer circumference, and minimum_overlap_mm axial contact length. "
    "Meet all limits simultaneously under independent cam and roller radius errors +/-0.05 each, eccentricity error +/-0.03, "
    "guide X error +/-0.25 and roller axial displacement +/-0.5. Bore and widths exact. "
    "Use 0.01 mm increments for R (8..25), r (4..10), e (1..7), and whole mm widths (5..10). "
    "Minimize total finished volume while leaving a small safety margin. No explanation."
)


def contract(case, *, margin=False):
    _, stroke, angle, guide = case
    if margin:
        return {
            "stroke_mm": [round(stroke[0] + 0.03, 2), round(stroke[1] - 0.03, 2)],
            "max_pressure_deg": angle - 1,
            "guide_y_mm": [guide[0] + 0.4, guide[1] - 0.4],
            "minimum_web_mm": 2.3,
            "minimum_overlap_mm": 5.4,
        }
    return {
        "stroke_mm": stroke,
        "max_pressure_deg": angle,
        "guide_y_mm": guide,
        "minimum_web_mm": 2,
        "minimum_overlap_mm": 5,
    }


def request(case):
    public = {**contract(case), "guide_x_mm": case[0]}
    wire = grid_pilot._generation_body({"public": public})
    wire.update(
        instructions=PROMPT,
        max_output_tokens=4096,
        metadata={"data_gen_request": key(["cam/1", PROMPT, public])},
    )
    return wire


def jobs():
    return [("cam", i, request(c)) for i, c in enumerate(CASES)]


def plan():
    return {
        "schema": "cam/1",
        "wires": [key(w) for _, _, w in jobs()],
        "rule": "Report nominal contact separately; require complete editable annuli, webs, pressure, travel, stroke and axial contact at all 32 error corners. No retry.",
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 3,
            "max_output": 4096,
            "tokens": 3 * 6144,
            "micro_usd": 770000,
        },
    }


def run(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 77
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit external synthetic 77 cent campaign required")
    return mount_concepts._collect(root, plan(), jobs())


def margin_plan(root):
    answers = mount_concepts._restore(root, plan(), jobs())
    if (
        key(answers)
        != "ebc2b3a483b586283b7af993f2ba973e1b38ea5d721629db10701bb5b37664ed"
    ):
        raise ValueError("unreviewed cam drawings")
    batch = []
    for i, case in enumerate(CASES):
        rule = contract(case, margin=True)
        data = {
            **rule,
            "guide_x_mm": case[0],
            "previous": answers[i],
            "previous_envelope": cam_envelope.check(
                case[0], dimensions(answers[i]), rule
            ),
        }
        wire = grid_pilot._generation_body({"public": data})
        instructions = (
            PROMPT
            + " Revise the previous design for these stricter limits. Previous_envelope is computed for the entire error box and lists violations against the new limits. Meet the new limits even at worst case. Return the entire new drawing."
        )
        wire.update(
            instructions=instructions,
            max_output_tokens=4096,
            metadata={"data_gen_request": key(["cam-margin/1", instructions, data])},
        )
        batch.append(("cam_margin", i, wire))
    return {
        **plan(),
        "schema": "cam-margin/1",
        "rule": "Nominal STEP contact, all 32 corners and continuous error box under tightened limits. No retries.",
        "wires": [key(w) for _, _, w in batch],
    }, batch


def revise(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 77
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 77 cent revision budget required")
    frozen, batch = margin_plan(root)
    return mount_concepts._collect(root / "margin", frozen, batch)


def dimensions(answer):
    if not isinstance(answer, dict) or set(answer) != set(FIELDS):
        raise ValueError("expected cam drawing")
    for field, (low, high, scale) in zip(
        FIELDS,
        ((8, 25, 100), (4, 10, 100), (1, 7, 100), (5, 10, 1), (5, 10, 1)),
        strict=True,
    ):
        value = number(answer[field])
        if not low <= value <= high or abs(round(value * scale) - value * scale) > 1e-9:
            raise ValueError("invalid cam drawing dimension")
    return [answer[k] for k in FIELDS]


def _bodies(case, drawing, errors):
    R, r, e, w, t = drawing
    a, b, c, d, z = errors
    R += a
    r += b
    e += c
    x = case[0] + d
    y = e + math.sqrt((R + r) ** 2 - x * x)

    def ring(center, pivot, outer, bore, width, offset):
        return {
            "center_mm": center,
            "bore_mm": pivot,
            "radius_mm": outer,
            "bore_radius_mm": bore,
            "z_mm": [offset - width / 2, offset + width / 2],
            "volume_mm3": math.pi * (outer**2 - bore**2) * width,
        }

    return ring([0, e], [0, 0], R, 3, w, 0), ring([x, y], [x, y], r, 2, t, z)


def _build(folder, body):
    x, y = body["center_mm"]
    lo, hi = body["z_mm"]
    radius = body["radius_mm"]
    bore = body["bore_radius_mm"]
    pivot = body["bore_mm"]
    program = [
        {"id": "blank", "op": "add", "shape": ["z", x, y, lo, hi - lo, radius]},
        {"id": "bore", "op": "cut", "shape": ["z", *pivot, lo - 1, hi - lo + 2, bore]},
    ]
    task = {
        "schema": "data-gen/task/1",
        "public": {
            "brief": "Bored circular contact member.",
            "parameters": {},
            "bounds": [x - radius, y - radius, lo, x + radius, y + radius, hi],
        },
        "private": {
            "regions": [
                {
                    "id": "bore_void",
                    "expect": "void",
                    "shape": ["z", *pivot, lo, hi - lo, bore],
                }
            ]
        },
    }
    actions = iter([{"tool": "build", "program": program}, {"tool": "submit"}])
    result = session.run(task, folder, lambda _: next(actions), "cam-pilot", 2)
    if result["status"] != "passed_checks":
        raise ValueError("failed annulus build")
    step = folder / "model.step"
    history.recover(step, replay=True)
    return step


def corners():
    return product(*[(-v, v) for v in (0.05, 0.05, 0.03, 0.25, 0.5)])


def evaluate(folder, case, answer, *, margin=False):
    try:
        drawing = dimensions(answer)
    except ValueError:
        return {"status": "invalid_output"}
    rule = contract(case, margin=margin)
    bodies = _bodies(case, drawing, [0] * 5)
    if bodies[0]["radius_mm"] <= 3 + drawing[2]:
        return {"status": "open_bore"}
    folder.mkdir(mode=0o700)
    disk, roller = (
        _build(folder / name, body)
        for name, body in zip(("cam", "roller"), bodies, strict=True)
    )
    ledger.durable(folder / "contract.json", rule)
    nominal = cam.run(folder / "nominal", disk, roller, rule)
    audit = loads(critic._artifact(folder, "nominal/audit.json"))
    if any(body is None for body in audit["bodies"]):
        return {"status": "unverified"}
    for expected, observed in zip(bodies, audit["bodies"], strict=True):
        for field in expected:
            a, b = expected[field], observed[field]
            if (math.dist(a, b) if isinstance(a, list) else abs(a - b)) > cam.EPS:
                raise ValueError("drawing inconsistent with imported STEP")
    rows = [
        {"errors_mm": errors, **cam.assess(*_bodies(case, drawing, errors), rule)}
        for errors in corners()
    ]
    ledger.durable(folder / "corners.json", rows)
    passed = sum(not r["failures"] for r in rows)
    result = {
        "status": "pass"
        if nominal["status"] == "verified_contact" and passed == 32
        else "fail",
        "nominal": nominal["status"],
        "nominal_failures": nominal["failures"],
        "poses": nominal.get("poses", 0),
        "audit_id": nominal["audit_id"],
        "corner_passes": passed,
        "failures": sorted({f for r in rows for f in r["failures"]}),
        "volume_mm3": sum(b["volume_mm3"] for b in audit["bodies"]),
    }
    if margin:
        result["envelope"] = cam_envelope.check(case[0], drawing, rule)
        if result["envelope"]["failures"]:
            result["status"] = "fail"
    return result


def score(root, *, replay=False, margin=False):
    if margin:
        frozen, batch = margin_plan(root)
        root = root / "margin"
    else:
        frozen, batch = plan(), jobs()
    answers = mount_concepts._restore(root, frozen, batch)
    out = root / "verification"
    if replay:
        recipes.private(out)
    elif out.exists() or out.is_symlink():
        raise ValueError("use replay")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            runs = [
                pool.submit(evaluate, work / str(i), c, answers[i], margin=margin)
                for i, c in enumerate(CASES)
            ]
            result = {
                "answers_id": key(answers),
                "rows": [job.result() for job in runs],
                "manufacturing_qualified": False,
            }
        ledger.durable(work / "score.json", result)
        if replay:
            for path in work.rglob("*"):
                if path.name not in (
                    "score.json",
                    "model.step",
                    "model.step.json",
                    "corners.json",
                    "contract.json",
                    "audit.json",
                ):
                    continue
                if path.read_bytes() != critic._artifact(
                    out, str(path.relative_to(work))
                ):
                    raise ValueError("changed cam evidence")
        else:
            work.rename(out)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("run", "score", "replay", "revise", "score-margin", "replay-margin"),
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    if args.action == "run":
        result = run(args.root, consent=args.send_synthetic, cents=args.approve_cents)
    elif args.action == "revise":
        result = revise(
            args.root, consent=args.send_synthetic, cents=args.approve_cents
        )
    else:
        result = score(
            args.root,
            replay=args.action.startswith("replay"),
            margin=args.action.endswith("-margin"),
        )
    print(json.dumps(result))
