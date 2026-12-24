"""Open concept selection for a synthetic motor mount. No drawing examples."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger, privacy, responses
from data_gen.cad import critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot, mount_checks, rail_checks, rail_geometry

INSTRUCTIONS = (
    "Choose three mechanically distinct mount architectures for the same application. No preferred architecture. "
    'Return exactly one JSON object {"concepts":[{"name":"...","mechanism":"...","tradeoff":"..."},...],"preferred":0}. '
    "Preferred is a zero-based index. Plain English, no CAD or dimensions yet. Each mechanism should specify what is fixed, what moves, how adjustment and locking work, shaft clearance and the service sequence. "
    "Different dimensions or simply adding an actuator to the same support are not distinct. Favor implementable mechanisms with few parts. Each field under 600 characters."
)
GOAL = (
    "Manually adjust belt tension by shifting either square motor continuously in X, -10 to +10 mm, no rotation. "
    "Motor side/pitch pairs 42/32 and 58/46 mm (four R2 flange holes on square pitch). Centered at nominal, vertical R5 shaft down, R11 pilot projects 4 mm. "
    "Allow vertical removal from above without removing fixed supports. No table below the shaft. "
    "Four existing R3 anchor holes at all combinations of X +/-64, Y +/-44. Overall footprint 150 by 106 mm centered at origin. "
    "Use simple rectangular aluminum plate stock 6-10 mm thick, vertical through holes and straight round-ended slots. Standard hardware is idealized. "
    "Use 0.1 mm drawing increments, >=3 mm webs, 0.6 mm radial running clearance after a common guide-slot registration shift of +/-0.25 mm in both axes. "
    "Rank feasible layouts by least total rectangular aluminum stock volume then fewest custom pieces. Geometry and service only, not structural qualification."
)


def body():
    wire = grid_pilot._generation_body({"public": {"goal": GOAL}})
    wire.update(
        instructions=INSTRUCTIONS,
        max_output_tokens=2048,
        metadata={"data_gen_request": key(["open-mount/1", GOAL, INSTRUCTIONS])},
    )
    return wire


def plan():
    return {
        "schema": "open-mount/1",
        "goal": GOAL,
        "wire": key(body()),
        "limits": {
            **astra_pilot.LIMITS,
            "max_output": 2048,
            "calls": 1,
            "micro_usd": 160000,
        },
        "gate": "Both motor interfaces, service lift at center and both ends, entire adjustment path, guide perturbation, stock and cutter checks. Unsupported mechanisms not ranked.",
    }


def validate(value):
    privacy.check_payload(value)
    if (
        not isinstance(value, dict)
        or set(value) != {"concepts", "preferred"}
        or type(value["preferred"]) is not int
        or value["preferred"] not in range(3)
    ):
        raise ValueError("invalid concept selection")
    entries = value["concepts"]
    if not isinstance(entries, list) or len(entries) != 3:
        raise ValueError("expected three alternatives")
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"name", "mechanism", "tradeoff"}
            or not all(
                isinstance(s, str) and 0 < len(s.strip()) and len(s) <= 600
                for s in entry.values()
            )
        ):
            raise ValueError("invalid concept")
    if len({e["name"] for e in entries}) != 3:
        raise ValueError("duplicate names")
    return value


def generate(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 16
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("expected external output and 16-cent consent")
    with ledger.session(root, plan()) as book:
        ledger.durable(root / "plan.json", plan())
        reply, entry = astra_pilot.metered(book, "concepts", 0, body(), "author")
        entry["selection"] = validate(responses.message_json(reply))
        book.state["result"] = {"selection_id": key(entry)}
        ledger.checkpoint(book.path, book.state)
        return book.usage()


def selection(root):
    recipes.private(root)
    state = ledger.restore(root / "ledger.json")
    (entry,) = state["calls"]
    if (
        state["plan"] != key(plan())
        or key(loads(critic._artifact(root, "plan.json"))) != state["plan"]
        or state["limits"] != plan()["limits"]
        or state["result"] != {"selection_id": key(entry)}
    ):
        raise ValueError("changed selection")
    astra_pilot._verify_call(entry, body(), ["concepts", 0], "author")
    return validate(entry["selection"])


# Only this reviewed synthetic response may be forwarded for dimensioning.
SELECTION = "e385ecd0da261f7746fb5bb3912c2fcf9a138c2dfbf8bfba16bf253b706c52b7"
COMMON = (
    "Dimension the selected concept, not a different mechanism. Return ONLY one JSON drawing with literal numbers in mm on a 0.1 mm grid. "
    'If constraints conflict return {"infeasible":true}. All coordinates are in centered XY frame at mid travel. '
    "Use symmetry: positive quadrant dimensions imply all sign combinations. Plates are centered rectangles except the two side rails and guide strips. "
    "All cutouts through. All edges and cuts need >=3 clear material including after slot shifts. Anchors flush. Plate thicknesses 6..10 integers. "
    "Slots run parallel to X, with semicircular ends. half is the half-distance BETWEEN ROUND END CENTERS, not total length. "
    "Account for simultaneous +/-0.25 shifts in X and Y; 0.6 radial clearance must remain throughout travel. "
    "Only the guide slots shift, not shaft or mounting holes. Minimize stock after meeting constraints. "
)
DETAILS = (
    (
        'Return {"deck":[X,Y,t],"shaft":[half,radius],"small":[half,radius],"large":[half,radius]}. '
        "One separate X slot per flange screw centered on that motor mounting location, straight vertical shoulder shanks R1.8. Shaft slot centered at origin. Pilot raised clear by standard spacers."
    ),
    (
        'Return {"rails":[lengthX,innerY,outerY,t],"slide":[X,Y,t],"clamp":[x,y,half,radius],"strip":[lengthX,widthY,height,boltX]}. '
        "Two fixed guide strips centered in X along OUTER edges of rails, flush with outerY; each has two R1.5 mounting bores at +/-boltX on its width centerline, matching rail bores. "
        "Strip height 6..10 integer. Leave 0.4..0.9 lateral gap between slide and strip on each side when loose. Strips must extend at least as far in X as moving slide edges at both limits. Clamp heads retain slide."
    ),
    (
        'Return {"rails":[lengthX,innerY,outerY,t],"slide":[X,Y,t],"clamp":[x,y,half,radius],"roller":[x,y]}. '
        "Four idealized standard R4 adjustable bearing rollers on fixed vertical axles R1.5 on rails outside slide (inverse kinematics: fixed bearings, moving straight edges). "
        "Loose lateral gap 0.4..0.9 to slide edges on each side before take-up. Roller footprint inside rail. Roller centers X>=12 and >=2 mm inside slide ends throughout travel. "
    ),
)
RAILS = (
    " Two fixed rails run along X from innerY to outerY (mirrored below); anchors at +/-64,+/-44. Leave open shaft gap, innerY>=13. "
    "Slide above rails covers both motor bolt patterns with one R12 pilot opening and eight R2 holes, and overhangs neither rail ends nor footprint throughout. "
    "Four fixed vertical clamp studs in rail bores R2.5 at (+/-x,+/-y), with matching separate slide slots centered at those positions. Radius 3..3.5. "
    "Stud R6 heads inside moving slide footprint throughout by >=0.5, centers >=8 from larger motor body throughout. Hardware on top, no threads modeled. "
    "All holes, slots and anchor clearances must fit. Include edge margin on rail bores. Footprint extends to X +/-75 and Y +/-53."
)


def layout_body(value, i, *, extended=False):
    if key(value) != SELECTION:
        raise ValueError("unsupported concept set")
    data = {"goal": GOAL, "concept": value["concepts"][i]}
    wire = grid_pilot._generation_body({"public": data})
    text = COMMON + DETAILS[i] + (RAILS if i else "")
    wire.update(
        instructions=text,
        max_output_tokens=4096 if extended else 2048,
        metadata={
            "data_gen_request": key(
                ["layout/2" if extended else "layout/1", data, text]
            )
        },
    )
    return wire


def layouts_plan(value, *, extended=False):
    indices = range(1, 3) if extended else range(3)
    return {
        "schema": "layout/2" if extended else "layout/1",
        "source": key(value),
        "goal": key(plan()),
        "wires": [key(layout_body(value, i, extended=extended)) for i in indices],
        "limits": {
            **astra_pilot.LIMITS,
            "calls": len(indices),
            "micro_usd": 520000 if extended else 470000,
            "max_output": 4096 if extended else 2048,
        },
    }


def dimensions(root, *, consent, cents, extended=False):
    if (
        consent is not True
        or type(cents) is not int
        or cents != (52 if extended else 47)
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("unexpected campaign consent")
    value = selection(root)
    plan_data = layouts_plan(value, extended=extended)
    if extended:
        layouts(root)
    folder = root / ("extended" if extended else "layouts")
    jobs = _layout_jobs(value, extended)
    return _collect(folder, plan_data, jobs)


def _layout_jobs(value, extended):
    return [
        ("layout", i, layout_body(value, i, extended=extended))
        for i in range(1 if extended else 0, 3)
    ]


def _collect(folder, frozen, jobs):
    if [key(wire) for _, _, wire in jobs] != frozen["wires"]:
        raise ValueError("changed request sequence")
    with ledger.session(folder, frozen) as book:
        ledger.durable(folder / "plan.json", frozen)
        for name, i, wire in jobs:
            reply, entry = astra_pilot.metered(book, name, i, wire, "author")
            try:
                answer = responses.message_json(reply)
                privacy.check_payload(answer)
            except (ledger.Halt, TypeError, ValueError, RecursionError):
                answer = None
            entry["answer"] = answer
            ledger.checkpoint(book.path, book.state)
        book.state["result"] = {"answers_id": key(book.state["calls"])}
        ledger.checkpoint(book.path, book.state)
        return book.usage()


def layouts(root, *, extended=False):
    value = selection(root)
    plan_data = layouts_plan(value, extended=extended)
    folder = root / ("extended" if extended else "layouts")
    return _restore(folder, plan_data, _layout_jobs(value, extended))


def _restore(folder, plan_data, jobs):
    expected = plan_data["limits"]["calls"]
    recipes.private(folder)
    state = ledger.restore(folder / "ledger.json")
    calls = state["calls"]
    if (
        key(plan_data) != state["plan"]
        or key(loads(critic._artifact(folder, "plan.json"))) != state["plan"]
        or state["limits"] != plan_data["limits"]
        or len(calls) != expected
        or len({c["provider_id"] for c in calls}) != expected
        or state["result"] != {"answers_id": key(calls)}
    ):
        raise ValueError("unbound layouts")
    for c, (name, i, wire) in zip(calls, jobs, strict=True):
        astra_pilot._verify_call(c, wire, [name, i], "author")
    return [c["answer"] for c in calls]


DRAWINGS = "dae054e3475da1f378e184854a89581e69e47a45b03494912a5286b95c187359"
KINDS = ("strip", "roller")


def revision_body(value, answers, i):
    if key(answers) != DRAWINGS:
        raise ValueError("unexpected dimensions; never forward arbitrary text")
    wire = layout_body(value, i + 1, extended=True)
    data = answers[i]
    stress = mount_checks.sensitivity(rail_checks.BRIEF, rail_checks.drawing(data))
    feedback = {
        "draft": data,
        "issues": rail_checks.inspect(data, KINDS[i]),
        "worst_web_mm": min(r["slide_ligament_mm"] for r in stress),
        "worst_stud_clearance_mm": round(
            min(r["guide_clearance_mm"] for r in stress), 6
        ),
    }
    wire["instructions"] += (
        " Repair your drawing after the independent measurement below. The slide edge web is measured to the slot boundary, including the full shift. "
        "Return the entire corrected drawing. You may change any dimension, including the clamp layout. Use the full footprint if necessary. "
        "Driver clearance from a fixed stud to the larger moving motor square is Euclidean, including near corners. Ensure guide hardware and clamp heads do not collide."
    )
    wire["input"] += "\n" + json.dumps(feedback, sort_keys=True)
    wire["metadata"] = {
        "data_gen_request": key(["revision/1", wire["input"], wire["instructions"]])
    }
    return wire


def revision_plan(root):
    value = selection(root)
    answers = layouts(root, extended=True)
    wires = [revision_body(value, answers, i) for i in range(2)]
    return wires, {
        **layouts_plan(value, extended=True),
        "schema": "revision/1",
        "drafts": key(answers),
        "wires": list(map(key, wires)),
    }


def revise(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 52
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("unexpected revision consent")
    wires, frozen = revision_plan(root)
    return _collect(
        root / "revision",
        frozen,
        [("revision", i, wire) for i, wire in enumerate(wires)],
    )


def revisions(root):
    wires, frozen = revision_plan(root)
    return _restore(
        root / "revision",
        frozen,
        [("revision", i, wire) for i, wire in enumerate(wires)],
    )


def ranking(results):
    eligible = [
        (r["billet_mm3"], r["custom_pieces"], name)
        for name, r in results.items()
        if r["status"] == "clear"
    ]
    return [name for _, _, name in sorted(eligible)]


def score(root, *, replay=False, refine=False):
    initial = layouts(root)
    drafts = layouts(root, extended=True)
    answers = revisions(root)
    output = root / ("refinement" if refine else "verification")
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("verification exists; use replay")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        if refine:
            # Independently verify the original winner before adapting it.
            original = score(root, replay=True)
            if original["ranking"][:1] != ["roller"]:
                raise ValueError("expected a passing roller winner")
            modified = rail_checks.refine_roller(answers[1])
            results = {
                "roller": rail_geometry.evaluate(
                    work / "roller", modified, "roller", wide=True
                )
            }
        else:
            results = {
                k: rail_geometry.evaluate(work / k, a, k)
                for k, a in zip(KINDS, answers, strict=True)
            }
        report = {
            "preferred": selection(root)["preferred"],
            "initial_id": key(initial),
            "deck": rail_checks.deck_conflict(),
            "drafts_id": key(drafts),
            "before": {
                k: rail_checks.inspect(a, k) for k, a in zip(KINDS, drafts, strict=True)
            },
            "answers_id": key(answers),
            "results": results,
            "ranking": ranking(results),
            "manufacturing_qualified": False,
        }
        if refine:
            report.update(
                origin="offline_search",
                drawing=modified,
                shift_mm=0.5,
                slot_limit_mm=3.6,
                original_id=key(original),
            )
        ledger.durable(work / "score.json", report)
        if replay:
            for name in ("score.json", "motion.json", "model.step", "model.step.json"):
                for path in work.rglob(name):
                    if path.read_bytes() != critic._artifact(
                        output, str(path.relative_to(work))
                    ):
                        raise ValueError("changed competition evidence")
        else:
            work.rename(output)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "concepts",
            "layouts",
            "extended",
            "revise",
            "score",
            "replay",
            "refine",
            "replay-refinement",
        ),
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    if args.action in ("score", "replay", "refine", "replay-refinement"):
        result = score(
            args.root,
            replay=args.action.startswith("replay"),
            refine=args.action in ("refine", "replay-refinement"),
        )
    else:
        options = {"consent": args.send_synthetic, "cents": args.approve_cents}
        if args.action == "concepts":
            result = generate(args.root, **options)
        elif args.action == "revise":
            result = revise(args.root, **options)
        else:
            result = dimensions(
                args.root, extended=args.action == "extended", **options
            )
    print(json.dumps(result))
