"""Metered adjustable motor mount design trial, with separate offline checks."""

import argparse
import json
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger, responses
from data_gen.cad import critic, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot, mount_checks, mount_geometry

INSTRUCTIONS = (
    "Design a compact adjustable motor mount for both motors, using two centered rectangular aluminum plates. "
    'Return ONLY one JSON drawing {"base":[lengthX,widthY,thickness],"slide":[lengthX,widthY,thickness],'
    '"base_cuts":[...],"slide_cuts":[...],"studs":[[x,y],...]}. '
    "All numbers literal mm. Cut format [x,y,r] for round bore or [leftX,rightX,y,r] for horizontal round-ended slot (end CENTER coordinates). "
    "Every cut goes through its plate. List EVERY cut separately, no mirroring by host. No other cuts. "
    "Plate coordinates centered at (0,0); slide adjusts over base along X between -travel and +travel. "
    "Choose both footprints and integer thicknesses 6..10 within the stated envelopes. Slide stays within base throughout. "
    "Leave >=3 mm solid ligament between any two cuts and from cuts to plate edges. Minimize stock without sacrificing fit. "
    "Base: four R3 anchor holes at all sign combinations of anchorXY, and a central slot for the moving R5 output shaft with >=1 radial clearance, radius <=8. "
    "Choose four fixed stud centers in a rectangle symmetric about both axes. Base needs R2.5 bores at those centers. "
    "Slide: four individual slots for fixed R2.5 stud shanks, radius 3..3.5, >=0.5 clearance at all positions. "
    "Stud heads R6 must stay fully above the slide footprint, with tool access R7 free of both motor bodies by >=1 mm throughout travel. "
    "Anchor heads are recessed flush. Slide needs ONE central circular pilot clearance hole R11.5..12 for a downward R11 motor pilot. "
    "Also put eight R2 mounting bores on slide: four per motor on square patterns centered on the pilot; pitch is center distance along each axis. "
    "Motor bodies square in XY, centered on slide, output shaft down. Motor flange screws removed from above before vertical replacement. "
    "Fasteners are idealized; omit threads. Do not include prose."
)

BRIEFS = (
    {
        "travel": 10,
        "anchorXY": [64, 44],
        "base_max": [150, 106],
        "slide_max": [112, 98],
        "motors": [[42, 32], [58, 46]],
    },
    {
        "travel": 15,
        "anchorXY": [78, 49],
        "base_max": [174, 116],
        "slide_max": [132, 106],
        "motors": [[44, 34], [64, 50]],
    },
    {
        "travel": 7,
        "anchorXY": [55, 42],
        "base_max": [128, 100],
        "slide_max": [102, 96],
        "motors": [[40, 32], [54, 44]],
    },
)
RULE = "Exact interfaces, 3 mm ligaments, swept containment, access, STEP history, vertical cutter access, continuous adjustment and lift-out clearance. No retry."
RESERVE = (
    " Additional design requirement: prioritize margin over stock savings. "
    "All four guide slots may shift together relative to the slide by up to 0.25 mm in X AND 0.25 mm in Y. "
    "Maintain 0.5 stud clearance and 3 mm webs even after this shift. "
    "At nominal leave at least 0.5 mm EXTRA beyond the stated limits on inter-cut and edge webs, head containment, tool access and shaft radial clearance. "
    "Use the full available plate envelopes if helpful."
)


NOMINAL = "motor-mount/1"
BUFFERED = "motor-mount-reserve/1"
EXTENDED = "motor-mount-reserve/2"
COMPACT = "motor-mount-compact/1"
DECIMAL = "motor-mount-decimal/1"
PRECISION = (
    " Use only coordinates, dimensions and radii on a 0.1 mm grid. "
    "Increase the required radial stud clearance after the X and Y shifts to 0.6 mm. "
    "Prefer simple round numbers and leave slack; no need to find a mathematical minimum."
)
OPTIMIZE = (
    " Within those requirements minimize total rectangular billet volume. "
    "Aim to stay under 115% of the nominal stock-only baseline volume provided in cubic mm. "
    "This target is secondary to the required margins."
)
STOCK_BASELINES = (115476, 155592, 96840)


def request(brief, campaign=NOMINAL):
    data = {
        **brief,
        "motors_format": "[square body side, square bolt pitch]",
        "max_format": "[lengthX,widthY]",
    }
    if campaign in (COMPACT, DECIMAL):
        data["baseline_volume_mm3"] = STOCK_BASELINES[BRIEFS.index(brief)]
    body = grid_pilot._generation_body({"public": data})
    body["instructions"] = INSTRUCTIONS + (RESERVE if campaign != NOMINAL else "")
    if campaign in (COMPACT, DECIMAL):
        body["instructions"] += OPTIMIZE
    if campaign == DECIMAL:
        body["instructions"] += PRECISION
    if campaign in (EXTENDED, COMPACT, DECIMAL):
        body["max_output_tokens"] = 2048
    body["metadata"] = {
        "data_gen_request": key(
            [
                "mount-v2" if campaign == EXTENDED else "mount-v1",
                data,
                body["instructions"],
            ]
        )
    }
    return body


def plan(campaign=NOMINAL):
    if campaign not in (NOMINAL, BUFFERED, EXTENDED, COMPACT, DECIMAL):
        raise ValueError("unknown campaign")
    limits = {**astra_pilot.LIMITS, "calls": len(BRIEFS), "micro_usd": 310000}
    if campaign in (EXTENDED, COMPACT, DECIMAL):
        limits.update(max_output=2048, micro_usd=470000)
    return {
        "schema": campaign,
        "rule": RULE
        + (RESERVE if campaign != NOMINAL else "")
        + (OPTIMIZE if campaign in (COMPACT, DECIMAL) else "")
        + (PRECISION if campaign == DECIMAL else ""),
        "wires": [key(request(b, campaign)) for b in BRIEFS],
        "limits": limits,
    }


def freeze(root, *, campaign=NOMINAL):
    if root.resolve().is_relative_to(ROOT):
        raise ValueError("use a fresh external directory")
    root.mkdir(mode=0o700)
    ledger.durable(root / "plan.json", plan(campaign))
    return key(plan(campaign))


def _check(root):
    recipes.private(root)
    saved = loads(critic._artifact(root, "plan.json"))
    campaign = saved.get("schema")
    if root.resolve().is_relative_to(ROOT) or key(saved) != key(plan(campaign)):
        raise ValueError("unexpected pilot plan")
    return campaign


def _verify(calls, campaign):
    if len({c["provider_id"] for c in calls}) != len(calls):
        raise ValueError("duplicate receipt")
    for i, c in enumerate(calls):
        astra_pilot._verify_call(
            c, request(BRIEFS[i], campaign), ["mount", i], "author"
        )
        if "drawing" not in c or (
            c["drawing"] is not None and not _numeric(c["drawing"])
        ):
            raise ValueError("missing prediction")


def run(root, *, consent, cents, finish=False):
    if consent is not True or type(cents) is not int:
        raise ValueError("explicit consent required")
    campaign = _check(root)
    if cents * 10000 != plan(campaign)["limits"]["micro_usd"]:
        raise ValueError("wrong campaign budget")
    folder = root / "inference"
    if finish:
        recipes.private(folder)
    with ledger.session(folder, plan(campaign), resume=finish) as book:
        calls = book.state["calls"]
        if finish:
            if len(calls) != 1 or book.usage()["unknown"]:
                raise ledger.Halt("expected one settled canary")
            _verify(calls, campaign)
        for i in range(1, len(BRIEFS)) if finish else range(1):
            reply, entry = astra_pilot.metered(
                book, "mount", i, request(BRIEFS[i], campaign), "author"
            )
            try:
                drawing = responses.message_json(reply)
                if not _numeric(drawing):
                    drawing = None
            except (ledger.Halt, ValueError, TypeError):
                drawing = None
            entry["drawing"] = drawing
            ledger.checkpoint(book.path, book.state)
        if finish:
            book.state["result"] = {"predictions_id": key(calls)}
            ledger.checkpoint(book.path, book.state)
        return book.usage()


def _numeric(data):
    if not isinstance(data, dict) or set(data) != {
        "base",
        "slide",
        "base_cuts",
        "slide_cuts",
        "studs",
    }:
        return False
    for name, values in data.items():
        if not isinstance(values, list) or len(values) > 24:
            return False
        for row in [values] if name in ("base", "slide") else values:
            if (
                not isinstance(row, list)
                or len(row) > 4
                or any(type(x) not in (int, float) or not -200 <= x <= 200 for x in row)
            ):
                return False
    return True


def predictions(root):
    campaign = _check(root)
    recipes.private(root / "inference")
    state = ledger.restore(root / "inference/ledger.json")
    calls = state["calls"]
    if (
        state["plan"] != key(plan(campaign))
        or state["limits"] != plan(campaign)["limits"]
        or len(calls) != len(BRIEFS)
        or state["result"] != {"predictions_id": key(calls)}
    ):
        raise ValueError("incomplete campaign")
    _verify(calls, campaign)
    return calls


def evaluate(folder, brief, drawing, campaign=NOMINAL):
    issues = mount_checks.inspect(brief, drawing)
    if issues:
        return {"passed": False, "issues": issues}
    if campaign != NOMINAL:
        issues = mount_checks.reserve_issues(brief, drawing)
        if campaign == DECIMAL:
            issues.extend(mount_checks.precision_issues(brief, drawing))
        if issues:
            return {
                "passed": False,
                "issues": issues,
                "margins_mm": mount_checks.margins(brief, drawing),
            }
    folder.mkdir(mode=0o700)
    result = mount_geometry.audit(folder, brief, drawing)
    paths = result.pop("paths")
    ledger.durable(folder / "paths.json", paths)
    result.update(
        paths_id=key(paths),
        margins_mm=mount_checks.margins(brief, drawing),
        poses=sum(r["path"]["poses"] for r in paths.values()),
        adjustment=sum(name.startswith("adjust") for name in paths),
        service=sum(name.startswith("lift") for name in paths),
        issues=[
            name
            for name, r in paths.items()
            if r["path"]["status"] != "clear" or r["endpoint"]["status"] != "clear"
        ],
    )
    if result["passed"]:
        result["lower_bound_mm"] = min(
            r["path"]["lower_bound_mm"] for r in paths.values()
        )
    return result


def score(root, *, replay=False):
    calls = predictions(root)
    campaign = _check(root)
    output = root / "verification"
    if not replay and output.exists():
        raise ValueError("use replay for a completed campaign")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        results = []
        for i, (brief, c) in enumerate(zip(BRIEFS, calls, strict=True)):
            row = evaluate(work / str(i), brief, c["drawing"], campaign)
            results.append(row)
        report = {
            "predictions_id": key(calls),
            "rows": results,
            "manufacturing_qualified": False,
        }
        ledger.durable(work / "score.json", report)
        if replay:
            recipes.private(output)
            for name in ("score.json", "paths.json", "model.step", "model.step.json"):
                for path in work.rglob(name):
                    if (
                        critic._artifact(output, str(path.relative_to(work)))
                        != path.read_bytes()
                    ):
                        raise ValueError("changed mount evidence")
        else:
            work.rename(output)
    # Report the secondary stock target separately from the frozen pass/fail evidence.
    if campaign in (COMPACT, DECIMAL):
        for row, c, baseline in zip(results, calls, STOCK_BASELINES, strict=True):
            if row["passed"]:
                stock = sum(prod(c["drawing"][name]) for name in ("base", "slide"))
                row.update(
                    stock_mm3=stock, stock_target_met=stock * 100 < 115 * baseline
                )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "freeze",
            "freeze-reserve",
            "freeze-extended",
            "freeze-compact",
            "freeze-decimal",
            "canary",
            "finish",
            "score",
            "replay",
            "stress",
            "stress-step",
        ),
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("--send-synthetic-briefs", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    modes = {
        "freeze": NOMINAL,
        "freeze-reserve": BUFFERED,
        "freeze-extended": EXTENDED,
        "freeze-compact": COMPACT,
        "freeze-decimal": DECIMAL,
    }
    if args.action in modes:
        result = freeze(args.directory, campaign=modes[args.action])
    elif args.action in ("stress", "stress-step"):
        inspect = (
            mount_geometry.stress
            if args.action == "stress-step"
            else mount_checks.sensitivity
        )
        result = [
            inspect(b, c["drawing"])
            if not mount_checks.inspect(b, c["drawing"])
            else None
            for b, c in zip(BRIEFS, predictions(args.directory), strict=True)
        ]
    elif args.action in ("score", "replay"):
        result = score(args.directory, replay=args.action == "replay")
    else:
        result = run(
            args.directory,
            consent=args.send_synthetic_briefs,
            cents=args.approve_cents,
            finish=args.action == "finish",
        )
    print(json.dumps(result))
