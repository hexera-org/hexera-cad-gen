"""One-shot hinged cover design and measured correction on synthetic fixtures."""

import argparse
import base64
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger, responses
from data_gen.cad import assembly, attachment, critic, recipes, session
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot

BRIEFS = (
    [[32, 24, 2, 6, 1]],
    [[54, 31, 2, 5, -1]],
    [[30, 40, 2, 4, -1], [48, 14, 2, 7, 1]],
    [[48, 48, 2, 6, 1]],
)
PROMPT = (
    'Design only the minimum necessary reliefs for a hinged cover, in mm. Return JSON {"slots":[[side,xmin,xmax,depth],...]} or {"slots":[]} if none needed. '
    "Closed plate: X=0..60, Y=-24..24, Z=-2..2. Integral hinge about Y through the origin. It swings from closed to -90 degrees, so +X moves towards +Z. "
    "Fixed round bosses run parallel to Y. Each [X,Z,radius,penetration,side] has the given X,Z center. Side +1 extends inwards from Y=24 to 24-penetration; side -1 from -24 to -24+penetration. "
    "At every angle maintain >=0.5 mm separation from every boss. Cover must also work if ALL boss radii increase by 0.5 mm. "
    "A slot is a rectangular through notch in the CLOSED plate from xmin to xmax, cut inward from the given Y edge by depth. "
    "Use at most one per side. Use 0.5 mm increments within X=10..60, depth 1..10. End at 60 for a notch open at the free end. Leave no sliver narrower than 2 mm at the free end. "
    "Minimize removed plate area, but leave extra clearance for numerical verification. Preserve the central 28 mm wide band. No other geometry may change."
)
ROTATION = ("lid", [0, 0, 0], [0, 1, 0], -90)
MINIMUM = 0.5


def request(bosses):
    data = {"bosses": bosses}
    wire = grid_pilot._generation_body({"public": data})
    wire.update(
        instructions=PROMPT,
        max_output_tokens=4096,
        metadata={"data_gen_request": key(["hinge/1", PROMPT, data])},
    )
    return wire


def plan():
    return {
        "schema": "hinge/1",
        "wires": [key(request(b)) for b in BRIEFS],
        "rule": "Both radius settings, whole arc, replayed history, scoped removal only, no control edits. No automatic retry.",
        "limits": {
            **astra_pilot.LIMITS,
            "calls": len(BRIEFS),
            "max_output": 4096,
            "micro_usd": 1_030_000,
        },
    }


def drawing(value):
    if (
        not isinstance(value, dict)
        or set(value) != {"slots"}
        or not isinstance(value["slots"], list)
        or len(value["slots"]) > 2
    ):
        raise ValueError("invalid drawing")
    sides = set()
    for slot in value["slots"]:
        if (
            not isinstance(slot, list)
            or len(slot) != 4
            or not all(
                type(x) in (int, float) and abs(x) <= 60 and (2 * x) % 1 == 0
                for x in slot
            )
        ):
            raise ValueError("invalid half-millimeter dimensions")
        side, start, end, depth = slot
        if (
            side not in (-1, 1)
            or side in sides
            or not 10 <= start < end <= 60
            or 58 < end < 60
            or not 1 <= depth <= 10
        ):
            raise ValueError("outside relief scope")
        sides.add(side)
    return value


def run(root, *, consent, cents, finish=False):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 103
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("external output and explicit 103 cent consent required")
    if finish:
        recipes.private(root)
    with ledger.session(root, plan(), resume=finish) as book:
        calls = book.state["calls"]
        if finish:
            if (
                len(calls) != 1
                or book.usage()["unknown"]
                or key(loads(critic._artifact(root, "plan.json"))) != book.state["plan"]
            ):
                raise ledger.Halt("expected one settled canary")
            _verify(calls)
        else:
            ledger.durable(root / "plan.json", plan())
        for i in range(1, len(BRIEFS)) if finish else range(1):
            reply, entry = astra_pilot.metered(
                book, "hinge", i, request(BRIEFS[i]), "author"
            )
            try:
                entry["drawing"] = drawing(responses.message_json(reply))
            except (ValueError, TypeError, ledger.Halt):
                entry["drawing"] = None
            ledger.checkpoint(book.path, book.state)
        if finish:
            book.state["result"] = {"predictions_id": key(calls)}
            ledger.checkpoint(book.path, book.state)
        return book.usage()


def _verify(calls):
    if len({c["provider_id"] for c in calls}) != len(calls):
        raise ValueError("duplicate receipt")
    for i, c in enumerate(calls):
        astra_pilot._verify_call(c, request(BRIEFS[i]), ["hinge", i], "author")
        if c["drawing"] is not None:
            drawing(c["drawing"])


def predictions(root):
    recipes.private(root)
    state = ledger.restore(root / "ledger.json")
    calls = state["calls"]
    if (
        len(calls) != len(BRIEFS)
        or state["limits"] != plan()["limits"]
        or state["plan"] != key(plan())
        or key(loads(critic._artifact(root, "plan.json"))) != state["plan"]
        or state["result"] != {"predictions_id": key(calls)}
    ):
        raise ValueError("unbound predictions")
    _verify(calls)
    return calls


def _build(folder, brief, bounds, program, regions, params):
    task = {
        "schema": "data-gen/task/1",
        "public": {"brief": brief, "bounds": bounds, "parameters": params},
        "private": {"regions": regions},
    }
    actions = iter([{"tool": "build", "program": program}, {"tool": "submit"}])
    result = session.run(task, folder, lambda _: next(actions), "hinge-pilot", 2)
    if result["status"] != "passed_checks":
        raise ValueError(f"component failed: {result['status']}")
    return folder


def _lid(folder, slots):
    program = [{"id": "cover", "op": "add", "shape": ["box", 0, -24, -2, 60, 48, 4]}]
    for i, (side, x, end, depth) in enumerate(slots):
        program.append(
            {
                "id": f"notch{i}",
                "op": "cut",
                "shape": [
                    "box",
                    x,
                    24 - depth if side == 1 else -25,
                    -3,
                    end - x + int(end == 60),
                    depth + 1,
                    6,
                ],
            }
        )
    return _build(
        folder,
        "Hinged cover with protected central band and root.",
        [0, -24, -2, 60, 24, 2],
        program,
        [
            {
                "id": "band",
                "expect": "material",
                "shape": ["box", 0, -14, -2, 60, 28, 4],
            },
            {
                "id": "root",
                "expect": "material",
                "shape": ["box", 0, -24, -2, 10, 48, 4],
            },
        ],
        {},
    )


def _boss(folder, boss, *, enlarged=False, radii=None):
    x, z, r, depth, side = boss
    # Outside the plate's swept Y range a wider fixed flange preserves the
    # exact part bounds across both shank radii. Nearest flange is 2 mm away.
    y = 24 - depth if side == 1 else -27
    back = 26 if side == 1 else -30
    program = [
        {"id": "flange", "op": "add", "shape": ["y", x, back, z, 4, 4]},
        {"id": "shank", "op": "add", "shape": ["y", x, y, z, depth + 3, "$radius"]},
    ]
    bottom, top = (y, 30) if side == 1 else (-30, -24 + depth)
    return _build(
        folder,
        "Fixed cylindrical boss with exterior support.",
        [x - 4, bottom, z - 4, x + 4, top, z + 4],
        program,
        [
            {
                "id": "core",
                "expect": "material",
                "shape": ["y", x, y, z, depth + 3, "$radius"],
            }
        ],
        {"radius": radii or ([r + 1, r + 1.5] if enlarged else [r, r + 0.5])},
    )


def evaluate(folder, bosses, answer, *, enlarged=False, previous=None):
    if answer is None:
        return {"status": "invalid_output"}
    slots = drawing(answer)["slots"]
    folder.mkdir(mode=0o700)
    parts = [
        (
            "lid",
            _lid(folder / "original", [] if previous is None else previous["slots"]),
        )
    ]
    for i, boss in enumerate(bosses):
        name = f"boss{i}"
        parts.append((name, _boss(folder / name, boss, enlarged=enlarged)))
    options = {
        "rotation": ROTATION,
        "sections": [[x, side * (24 - d / 2), z, 14] for x, z, _, d, side in bosses],
    }
    out = folder / "assembly"
    control = bosses == BRIEFS[-1]
    if slots and not control:
        options.update(
            replace=("lid", _lid(folder / "revised", slots)),
            scope={
                "mode": "remove",
                "windows": [["box", 10, y, -3, 51, 11, 6] for y in (-25, 14)],
            },
        )
    result = assembly.run(out, parts, MINIMUM, **options)
    audit = loads(critic._artifact(out, "audit.json"))
    before = [r for r in audit["original"] if "path" in r]
    after = [r for r in audit.get("revised", audit["original"]) if "path" in r]
    if len(after) != len(bosses) * 2 or any(
        r["static_status"] != "clear" for r in before
    ):
        raise ValueError("invalid hinge fixture")
    expected = {"clear"} if control else {"interference", "insufficient_clearance"}
    if previous is None and any(r["status"] not in expected for r in before):
        raise ValueError("unexpected original sweep")
    return {
        "status": "unnecessary_edit" if control and slots else result["status"],
        "settings": result["settings"],
        "paths": len(after),
        "paths_clear": sum(r["status"] == "clear" for r in after),
        "poses": sum(r["path"]["poses"] for r in after),
        "removed_mm3": sum(4 * (b - a) * depth for _, a, b, depth in slots),
        "audit_id": result["audit_id"],
        "baseline_angles": [
            r["path"]["rotation"]["angle_deg"]
            for r in before
            if "rotation" in r["path"]
        ],
    }


def score(root, *, replay=False, enlarged=False, corrected=False):
    calls = predictions(root)
    output = root / ("enlarged" if enlarged else "verification")
    answers = [c["drawing"] for c in calls]
    if corrected:
        enlarged = True
        output = root / "correction-check"
        answers = corrections(root) + [answers[-1]]
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("use replay on a completed pilot")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [
                pool.submit(
                    evaluate,
                    work / str(i),
                    b,
                    answers[i],
                    enlarged=enlarged,
                    previous=c["drawing"] if corrected else None,
                )
                for i, (b, c) in enumerate(zip(BRIEFS, calls, strict=True))
            ]
            rows = [j.result() for j in jobs]
        result = {
            "predictions_id": key([calls, answers]) if corrected else key(calls),
            "rows": rows,
            "manufacturing_qualified": False,
        }
        ledger.durable(work / "score.json", result)
        if replay:
            for path in work.rglob("*"):
                if not path.is_file() or not (
                    path.name in ("score.json", "model.step", "model.step.json")
                    or path.parent.name == "assembly"
                ):
                    continue
                if path.read_bytes() != critic._artifact(
                    output, str(path.relative_to(work))
                ):
                    raise ValueError("changed hinge evidence")
        else:
            work.rename(output)
    return result


# Only the checked synthetic failure campaign can be forwarded. Never accept
# an arbitrary image path, private session or provider-authored URL.
DRAFTS = "55f47963144f6cdd79e7b634fa14d61094535c7d4935b39875b1d80e0a284a51"
AUDITS = "d3e095b0088dcb738d402767dee1d5da7b37f20c188ef6b7a26c0293a8accc7c"


def correction_plan(root):
    drafts = [c["drawing"] for c in predictions(root)]
    audits = [
        loads(critic._artifact(root, f"enlarged/{i}/assembly/audit.json"))
        for i in range(3)
    ]
    if key(drafts) != DRAFTS or key(audits) != AUDITS:
        raise ValueError("unreviewed hinge geometry")
    wires = []
    for i, audit in enumerate(audits):
        bosses = [[x, z, 3, d, s] for x, z, _, d, s in BRIEFS[i]]
        measurements = []
        images = []
        for row in audit["revised"]:
            if "path" not in row or row["values"]["radius"] != 3.5:
                continue
            path = row["path"]
            measurements.append(
                {
                    "boss": row["parts"][0],
                    "angle_deg": path["rotation"]["angle_deg"],
                    "gap_mm": path["measurement"]["distance_mm"],
                    "overlap_mm3": path["measurement"]["overlap_mm3"],
                }
            )
            section = row["sections"]
            raw = critic._artifact(
                root, f"enlarged/{i}/assembly/" + section["image"], 65536
            )
            if attachment.digest(raw) != section["png_sha256"]:
                raise ValueError("changed section")
            images.append(
                {
                    "type": "input_image",
                    "detail": "low",
                    "image_url": "data:image/png;base64,"
                    + base64.b64encode(raw).decode("ascii"),
                }
            )
        wire = request(bosses)
        wire["instructions"] += (
            " Repair the existing cover for NEW boss radii 3 and 3.5. Enlarge the current notches; material cannot be added. Return the entire final slot list. "
            "One section sheet per measured failure at radius 3.5, same order. Rows centered on each listed boss in order, columns normal to X,Y,Z, 14 mm square. Navy boss, cyan cover, red intersection. "
            "Section pixels are approximate. The measured angle is a witness, not necessarily the closest pose. Leave at least 0.3 extra mm beyond the required 0.5."
        )
        data = {"bosses": bosses, "previous": drafts[i], "failures": measurements}
        wire["input"] = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": "Correct this JSON drawing: "
                        + json.dumps(data, sort_keys=True),
                    },
                    *images,
                ],
            }
        ]
        wire["metadata"] = {
            "data_gen_request": key(
                ["hinge-correct/1", wire["input"], wire["instructions"]]
            )
        }
        wires.append(wire)
    return wires, {
        "schema": "hinge-correct/1",
        "drafts": DRAFTS,
        "audits": AUDITS,
        "wires": list(map(key, wires)),
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 3,
            "max_output": 4096,
            "micro_usd": 770000,
        },
    }


def correct(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 77
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 77 cent section transfer consent required")
    wires, frozen = correction_plan(root)
    folder = root / "corrections"
    with ledger.session(folder, frozen) as book:
        ledger.durable(folder / "plan.json", frozen)
        for i, wire in enumerate(wires):
            reply, entry = astra_pilot.metered(book, "correct", i, wire, "author")
            try:
                entry["drawing"] = drawing(responses.message_json(reply))
            except (ValueError, TypeError, ledger.Halt):
                entry["drawing"] = None
            ledger.checkpoint(book.path, book.state)
        book.state["result"] = {"predictions_id": key(book.state["calls"])}
        ledger.checkpoint(book.path, book.state)
        return book.usage()


def corrections(root):
    wires, frozen = correction_plan(root)
    folder = root / "corrections"
    recipes.private(folder)
    state = ledger.restore(folder / "ledger.json")
    calls = state["calls"]
    if (
        key(frozen) != state["plan"]
        or state["limits"] != frozen["limits"]
        or key(loads(critic._artifact(folder, "plan.json"))) != state["plan"]
        or len(calls) != 3
        or len({c["provider_id"] for c in calls}) != 3
        or state["result"] != {"predictions_id": key(calls)}
    ):
        raise ValueError("unbound corrections")
    for i, (c, wire) in enumerate(zip(calls, wires, strict=True)):
        astra_pilot._verify_call(c, wire, ["correct", i], "author")
    return [drawing(c["drawing"]) if c["drawing"] is not None else None for c in calls]


def margin(root):
    """Rebuild the three corrected designs for a stricter cross-grid challenge."""
    answers = corrections(root)
    radii = [3.5, 3.25, 3, 2.5, 2]

    def challenge(i):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            if answers[i] is None:
                return {"status": "invalid_output"}
            parts = [("lid", _lid(work / "lid", answers[i]["slots"]))]
            for j, boss in enumerate(BRIEFS[i]):
                name = f"boss{j}"
                parts.append((name, _boss(work / name, boss, radii=radii)))
            audit = work / "sweep"
            report = assembly.run(audit, parts, 0.8, rotation=ROTATION)
            rows = loads(critic._artifact(audit, "audit.json"))["original"]
            paths = [row["path"] for row in rows if "path" in row]
            if len(paths) != len(radii) * len(BRIEFS[i]):
                raise ValueError("incomplete hinge margin grid")
            if report["status"] == "clear":
                report["lower_bound_mm"] = min(path["lower_bound_mm"] for path in paths)
            return report

    with ThreadPoolExecutor(max_workers=3) as pool:
        return {
            "radii_mm": radii,
            "minimum_mm": 0.8,
            "rows": list(pool.map(challenge, range(len(answers)))),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "canary",
            "finish",
            "score",
            "replay",
            "stress",
            "replay-stress",
            "correct",
            "check-corrections",
            "replay-corrections",
            "margin",
        ),
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("--approve-cents", type=int)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--send-sections", action="store_true")
    args = parser.parse_args()
    if args.action in ("canary", "finish"):
        summary = run(
            args.directory,
            consent=args.send_synthetic,
            cents=args.approve_cents,
            finish=args.action == "finish",
        )
    elif args.action == "margin":
        summary = margin(args.directory)
    elif args.action == "correct":
        summary = correct(
            args.directory, consent=args.send_sections, cents=args.approve_cents
        )
    else:
        summary = score(
            args.directory,
            replay=args.action.startswith("replay"),
            enlarged=args.action in ("stress", "replay-stress"),
            corrected=args.action in ("check-corrections", "replay-corrections"),
        )
    print(json.dumps(summary))
