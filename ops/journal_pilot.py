"""Meter and replay three synthetic, brief-only stepped spindle designs."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger, responses
from data_gen.cad import assembly, critic, history, recipes, session
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot

CASES = (
    ("z", [0, 0, 0], [6, 7, 6.4], [4, 5, 4.6], [0.18, 0.38]),
    ("x", [0, -7, 12], [7, 8, 7.7], [3, 4, 3.35], [0.22, 0.44]),
    ("y", [6, 0, -4], [6.5, 7.5, 7.2], [4.5, 5.5, 4.85], [0.12, 0.31]),
)
MINIMUM = 0.1
ERRORS = {
    "shaft_radius_error_mm": 0.025,
    "bore_radius_error_mm": 0.02,
    "relative_offset_mm": 0.035,
    "axial_float_mm": 1.25,
}


def point(case, station):
    center = case[1].copy()
    center["xyz".index(case[0])] = station
    return center


def bounds(case, start, end, radius):
    return [
        v if i == "xyz".index(case[0]) else v + sign * radius
        for pos, sign in ((start, -1), (end, 1))
        for i, v in enumerate(point(case, pos))
    ]


def brief(case):
    axis, center, large, small, gap = case
    return {
        "public": {
            "brief": (
                f"Design only the removable stepped spindle along +{axis.upper()} through {center}. Stations are absolute {axis.upper()} coordinates. "
                "Keep a solid cylindrical head R10 from station -5 to -2. End the solid shaft at station 36. Two fixed plain bearings: "
                "rear stations 0..10 with bore radius parameter rear, front stations 21..33 with bore radius parameter front. Both have OD 24. "
                "Insert the spindle tip first, by translating from -42 offset to installed. Head must not enter bearings. No holes or other parts. "
                "Use exactly two uninterrupted cylindrical shaft lands after the head with a single shoulder anywhere from station 13 to 18. "
                f"Over the full independent tolerance stack the radial gap at each bearing must stay in {gap} mm. "
                "Each shaft radius has +/-0.025 error, each bore radius +/-0.020, plus up to 0.035 relative axis offset. Center the nominal gap in the permitted range. "
                "Both bearing lengths must remain fully covered even with +/-1.25 axial shift. Preserve at least 0.1 mm nominal clearance during insertion. "
                "All sizes are radii except OD. Do not model the bearings."
            ),
            "bounds": bounds(case, -5, 36, 10),
            "parameters": {"rear": large[:2], "front": small[:2]},
        },
        "hidden": {"rear": large[2], "front": small[2]},
    }


def request(case):
    wire = grid_pilot._generation_body(brief(case))
    wire["max_output_tokens"] = 2048
    return wire


def interfaces(case):
    return [
        {
            "shaft": "spindle",
            "bearing": name,
            "axis": case[0],
            "station_mm": point(case, start + length / 2),
            "datum_tolerance_mm": 0.001,
            "minimum_engagement_mm": length,
            "radial_gap_mm": case[4],
            **ERRORS,
        }
        for name, start, length in (("rear", 0, 10), ("front", 21, 12))
    ]


def plan():
    return {
        "schema": "journal/1",
        "cases": CASES,
        "contracts": [interfaces(c) for c in CASES],
        "wires": [key(request(c)) for c in CASES],
        "rule": "One program each. Nine settings, four public and five withheld. Exact head, two complete lands, shoulder within 13..18, solid stock, full nominal insertion, both installed journal contracts. No retry.",
        "minimum_mm": MINIMUM,
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 3,
            "tokens": 3 * 4096,
            "max_output": 2048,
            "micro_usd": 470000,
        },
    }


def _validate(calls):
    if len({c["provider_id"] for c in calls}) != len(calls):
        raise ValueError("duplicate journal receipt")
    for i, entry in enumerate(calls):
        case = CASES[i]
        astra_pilot._verify_call(entry, request(case), ["journal", i], "author")
        if entry["action"] is not None:
            grid_pilot.candidate(brief(case), entry["action"])


def run(root, *, consent, cents, finish=False):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 47
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 47 cent consent and external directory required")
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
            _validate(calls)
        else:
            ledger.durable(root / "plan.json", plan())
        for i in range(1, len(CASES)) if finish else range(1):
            case = CASES[i]
            reply, entry = astra_pilot.metered(
                book, "journal", i, request(case), "author"
            )
            try:
                action = responses.message_json(reply)
                grid_pilot.candidate(brief(case), action)
            except (
                ledger.Halt,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                ArithmeticError,
                RecursionError,
                SyntaxError,
            ):
                action = None
            entry["action"] = action
            ledger.checkpoint(book.path, book.state)
        if finish:
            book.state["result"] = {"predictions_id": key(calls)}
            ledger.checkpoint(book.path, book.state)
        return book.usage()


def predictions(root):
    recipes.private(root)
    state = ledger.restore(root / "ledger.json")
    calls = state["calls"]
    if (
        len(calls) != len(CASES)
        or state["plan"] != key(plan())
        or state["limits"] != plan()["limits"]
        or key(loads(critic._artifact(root, "plan.json"))) != state["plan"]
        or state["result"] != {"predictions_id": key(calls)}
    ):
        raise ValueError("unbound journal predictions")
    _validate(calls)
    return calls


def _build(folder, public, program, regions):
    task = {
        "schema": "data-gen/task/1",
        "public": public,
        "private": {"regions": regions},
    }
    actions = iter([{"tool": "build", "program": program}, {"tool": "submit"}])
    return session.run(task, folder, lambda _: next(actions), "journal-pilot", 2)[
        "status"
    ]


def _sleeve(folder, case, name, start, length, levels):
    axis = case[0]
    public = {
        "brief": "Plain cylindrical bearing with adjustable through bore.",
        "bounds": bounds(case, start, start + length, 12),
        "parameters": {name: levels},
    }
    program = [
        {"id": "sleeve", "op": "add", "shape": [axis, *point(case, start), length, 12]},
        {
            "id": "bore",
            "op": "cut",
            "shape": [axis, *point(case, start - 1), length + 2, "$" + name],
        },
    ]
    regions = [
        {
            "id": "passage",
            "expect": "void",
            "shape": [axis, *point(case, start), length, "$" + name],
        },
        {
            "id": "rim",
            "expect": "material",
            "shape": ["ring_" + axis, *point(case, start), length, "$" + name, 12],
        },
    ]
    if _build(folder, public, program, regions) != "passed_checks":
        raise ValueError("invalid sleeve fixture")


def _profile(case, rows, setting):
    """Recover the shoulder and check the full turned volume, not just a core."""
    if len(rows) != 2 or any(row["journal"]["status"] != "pass" for row in rows):
        return False
    lands = {row["parts"][0]: row["journal"]["shaft"] for row in rows}
    rear, front = lands["rear"], lands["front"]
    i = "xyz".index(case[0])
    start, shoulder = (p[i] for p in rear["rims_mm"])
    other, end = (p[i] for p in front["rims_mm"])
    expected = math.pi * (
        300
        + (shoulder + 2) * rear["radius_mm"] ** 2
        + (36 - shoulder) * front["radius_mm"] ** 2
    )
    return (
        abs(start + 2) < 1e-6
        and abs(end - 36) < 1e-6
        and abs(other - shoulder) < 1e-6
        and 13 - 1e-6 <= shoulder <= 18 + 1e-6
        and setting["faces"] == 7
        and math.isclose(setting["volume_mm3"], expected, rel_tol=1e-8)
    )


def evaluate(folder, case, action):
    if action is None:
        return {"status": "invalid_output"}
    folder.mkdir(mode=0o700)
    row = brief(case)
    public = grid_pilot.expanded(row)["public"]
    program = grid_pilot.candidate(row, action)
    regions = [
        {
            "id": "head",
            "expect": "material",
            "shape": [case[0], *point(case, -5), 3, 10],
        },
        {
            "id": "core",
            "expect": "material",
            "shape": [case[0], *point(case, -2), 38, 1],
        },
    ]
    status = _build(folder / "spindle", public, program, regions)
    if status != "passed_checks":
        return {"status": "component_failure", "component_status": status}
    parts = [("spindle", folder / "spindle")]
    for name, start, length in (("rear", 0, 10), ("front", 21, 12)):
        _sleeve(folder / name, case, name, start, length, public["parameters"][name])
        parts.append((name, folder / name))
    offset = [-42 if c == case[0] else 0 for c in "xyz"]
    report = assembly.run(
        folder / "audit",
        parts,
        MINIMUM,
        insertion=("spindle", offset),
        journals=interfaces(case),
    )
    audit = loads(critic._artifact(folder, "audit/audit.json"))
    settings = history.recover(folder / "spindle/model.step", replay=True)["history"][
        "tested_settings"
    ]
    paths = [r for r in audit["original"] if "path" in r]
    if len(paths) != 18 or len(settings) != 9 or report["journals_checked"] != 18:
        raise ValueError("incomplete pilot grid")
    profiles = sum(
        _profile(case, [p for p in paths if p["values"] == s["values"]], s)
        for s in settings
    )
    hidden = [
        r for r in paths if any(r["values"][k] == v for k, v in row["hidden"].items())
    ]
    if len(hidden) != 10:
        raise ValueError("incorrect holdout count")
    return {
        **report,
        "status": "profile_failure"
        if report["status"] == "clear" and profiles != 9
        else report["status"],
        "profiles_passed": profiles,
        "insertions_clear": sum(p["path"]["status"] == "clear" for p in paths),
        "journals_passed": sum(p["journal"]["status"] == "pass" for p in paths),
        "hidden_pairs_clear": sum(p["status"] == "clear" for p in hidden),
    }


def score(root, *, replay=False):
    calls = predictions(root)
    out = root / "verification"
    if replay:
        recipes.private(out)
    elif out.exists() or out.is_symlink():
        raise ValueError("use replay")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [
                pool.submit(evaluate, work / str(i), c, calls[i]["action"])
                for i, c in enumerate(CASES)
            ]
            result = {
                "predictions_id": key(calls),
                "rows": [job.result() for job in jobs],
                "manufacturing_qualified": False,
            }
        ledger.durable(work / "score.json", result)
        if replay:
            for path in work.rglob("*"):
                if not path.is_file() or not (
                    path.parent.name == "audit"
                    or path.name in ("score.json", "model.step", "model.step.json")
                ):
                    continue
                if path.read_bytes() != critic._artifact(
                    out, str(path.relative_to(work))
                ):
                    raise ValueError("changed journal evidence")
        else:
            work.rename(out)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("canary", "finish", "score", "replay"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    if args.action in ("canary", "finish"):
        result = run(
            args.root,
            consent=args.send_synthetic,
            cents=args.approve_cents,
            finish=args.action == "finish",
        )
    else:
        result = score(args.root, replay=args.action == "replay")
    print(json.dumps(result))
