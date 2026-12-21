"""Goal-only design: generate intent, freeze blind checks, then design from empty."""

import json
import math
import subprocess
from copy import deepcopy
from hashlib import sha256

from .. import author, privacy
from ..recheck import stable_step
from ..run import attempt, write
from ..strict import key
from . import session
from .language import gauges, lower

BRIEF = (
    "Invent one engineering problem from the goal. Return only a JSON object with "
    "keys brief (plain prose), bounds ([xmin,ymin,zmin,xmax,ymax,zmax] in mm) and parameters "
    "(object mapping 1..3 lowercase identifiers to two distinct numbers each, nominal first). "
    "Choose a specific function, dimensions, datums, mating interfaces, material that must "
    "remain and clearance that must be empty. Specify precisely how each parameter changes "
    "a functional interface. The exact envelope must stay fixed for all combinations. "
    "It must be feasible as one connected, editable solid. Leave the architecture open. "
    "No solution, operations, code, geometry arrays, test fixtures or catalog references in the prose."
)
CHECKS = (
    "You are an acceptance engineer. Derive hidden test volumes solely from the public "
    "requirements. Return a JSON object containing only regions, an array of 2..16 objects "
    "with id (unique lowercase identifier), expect (material or void) and shape (a volume "
    "array). Optional except is an array of volumes subtracted from that region. "
    "Check BOTH required material and required void at every setting, including the extent "
    "of each editable interface. At least one region must detect substituting the wrong "
    "setting of EACH parameter with all others fixed. Test requirements, not a specific "
    "construction. Do not return a program. "
    + author.PRIMITIVES.removesuffix(
        "Use every parameter by exact string reference $name. No expressions. "
    )
    + "Use $name or formula strings with = followed by bare variable names and arithmetic, "
    'e.g. "=width/2". Region repeat accepts a positive integer or $count with zero-based idx.'
)


MILLING_BRIEF = (
    " Require milling from one solid billet without enclosed voids. Include a "
    "functional tool-access requirement with an explicit tip location, allowed "
    "approach sides, cutter radius, stickout, holder radius and positive "
    "holder clearance in mm. State these in prose without prescribing a design."
)
MILLING_CHECKS = (
    ' Also return billet_milling:{"access":[{"id":"reach","tip_mm":[12,8,1],'
    '"from":["zmax"],"cutter_radius_mm":2,"stickout_mm":6,"holder_radius_mm":5,'
    '"holder_clearance_mm":0.1}]}. Replace every example value with requirements '
    "from the brief. Tip coordinates may use formulas. Use fixed tooling, "
    "holder radius at least cutter radius, clearance at least 0.001 and less than "
    "stickout, approach sides xmin, xmax, ymin, ymax, zmin or zmax. Each target "
    "needs one clear straight approach to a flat tip. At most 24 approaches total. "
    "If the brief limits approach directions, include max_directions (1..6) next to access."
)


def validate_goal(goal, turns):
    # Never reinterpret a task or program JSON document as shareable text.
    if (
        not isinstance(goal, str)
        or not goal.strip()
        or len(goal) > 2048
        or any(c in goal for c in "{}[]\x00\ufeff")
        or type(turns) is not int
        or not 4 <= turns <= 24
    ):
        raise ValueError("expected a plain prose goal and 4..24 total calls")
    privacy.check_payload(goal)


def _planning_call(propose, stage, request):
    privacy.check_request("author", request)
    reply = propose(stage, deepcopy(request))
    privacy.check_payload(reply)
    if not isinstance(reply, dict) or len(json.dumps(reply, allow_nan=False)) > 65536:
        raise ValueError("invalid planning response")
    return deepcopy(reply)


def generate(
    goal,
    root,
    propose,
    identity,
    turns,
    *,
    candidates=1,
    focus=None,
    billet_milling=False,
):
    """The two one-shot planners share no conversation or proposed geometry."""
    validate_goal(goal, turns)
    from .competition import budgets

    budgets(turns - 2, candidates)
    if not identity.strip() or root.exists() or type(billet_milling) is not bool:
        raise ValueError("invalid run")
    instructions = BRIEF
    checks = CHECKS
    if billet_milling:
        instructions += MILLING_BRIEF
        checks = CHECKS.replace("only regions", "regions") + MILLING_CHECKS
    if focus is not None:
        from .corpus import direction

        instructions += direction(focus)
    stage = "brief"
    try:
        public = _planning_call(
            propose, stage, {"instructions": instructions, "brief": goal}
        )
        session.validate_public(public)
        if billet_milling:
            public["brief"] = (
                "Mill from a single solid billet with no sealed cavities. "
                + public["brief"]
            )
        axes = public["parameters"]
        if not 1 <= len(axes) <= 3 or any(len(axis) != 2 for axis in axes.values()):
            raise ValueError("expected two settings per driving parameter")
        if len(public["brief"]) > 4096 or any(c in public["brief"] for c in "{}[]\x00"):
            raise ValueError("expected functional prose")
        stage = "checks"
        private = _planning_call(
            propose,
            stage,
            {
                "instructions": checks,
                "brief": public["brief"],
                "parameters": axes,
                "spec": {"bounds": public["bounds"]},
            },
        )
        session.fields(
            private, ["regions", "billet_milling"] if billet_milling else ["regions"]
        )
        if billet_milling:
            session.fields(private["billet_milling"], ["access"], ["max_directions"])
        task = {"schema": "data-gen/task/1", "public": public, "private": private}
        if len(json.dumps(task, allow_nan=False)) > 65536:
            raise ValueError("oversized task")
        grid, spec = session.validate(task)
        resolved = []
        for values in grid:
            regions = gauges(spec["regions"], values, preview=True)
            if {r["expect"] for r in regions} != {"material", "void"}:
                raise ValueError("both material and void required")
            resolved.append(regions)
        for _, i, j in _contrasts(grid):
            if resolved[i] == resolved[j]:
                raise ValueError("parameter missing from checks")
    except (OSError, subprocess.SubprocessError):
        return _stopped(root, stage, "adapter_error")
    except (
        ValueError,
        KeyError,
        TypeError,
        ArithmeticError,
        RecursionError,
        privacy.Halt,
    ):
        return _stopped(root, stage, "invalid_plan")
    origin = {
        "schema": "data-gen/invention/1",
        "goal": goal,
        "brief_id": key(public),
        "checks_id": key(private),
        "task_id": key(task),
        "planning_calls": 2,
        "total_call_limit": turns,
        "initial_program": [],
        "novelty_established": False,
    }
    if focus is not None:
        origin["exploration_cell"] = list(focus)
    if billet_milling:
        origin["billet_milling"] = True
    return session.starts(
        task,
        root,
        lambda request: propose("author", request),
        identity,
        turns - 2,
        origin=origin,
        candidates=candidates,
    )


def _stopped(root, stage, status):
    root.mkdir(mode=0o700)
    result = {
        "status": status,
        "stage": stage,
        "planning_calls": 1 if stage == "brief" else 2,
    }
    write(root / "result.json", result)
    return result


def _contrasts(grid):
    for axis in grid[0]:
        for i, values in enumerate(grid):
            if values[axis] != grid[0][axis]:
                continue
            for j, other in enumerate(grid):
                if other[axis] != values[axis] and other == {
                    **values,
                    axis: other[axis],
                }:
                    yield axis, i, j


def _challenge(program, spec, manifest, root, source, target):
    """Rebuild a known-good solid against another setting's frozen gauges."""
    actual = manifest[source]
    wanted = manifest[target]["values"]
    case = {
        "id": f"swap-{source}-{target}",
        "values": wanted,
        "steps": lower(program, actual["values"], require_all=True)[0],
        **session._case_spec(spec, wanted),
    }
    row = attempt(case, root, 30)
    path = root / case["id"] / "part.step"
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing challenge solid")
    data = stable_step(path.read_bytes())
    if (
        row["case_id"] != key({k: v for k, v in case.items() if k != "id"})
        or sha256(data).hexdigest() != actual["step_sha256"]
        or row["step_sha256"] != actual["step_sha256"]
        or row["structure"] != "pass"
        or row["crosscheck"]["status"] != "consistent"
        or row["status"] not in ("pass", "fail")
    ):
        raise ValueError("inconsistent challenge geometry")
    failures = []
    for region in case["spec"]["regions"]:
        check = row["checks"]["region:" + region["id"]]
        volume = check["violation_mm3"]
        capacity = check["fixture_mm3"]
        if (
            check["expected"] != region["expect"]
            or type(capacity) not in (int, float)
            or type(volume) not in (int, float)
            or not math.isfinite(capacity)
            or not capacity > 0
            or not 0 <= volume <= capacity * (1 + 1e-6)
            or check["status"] != ("fail" if volume else "pass")
        ):
            raise ValueError("invalid gauge challenge")
        if volume > 1e-6:
            failures.append({"region": region["id"], "violation_mm3": volume})
    if failures and row["status"] != "fail":
        raise ValueError("inconsistent challenge verdict")
    return {
        "solid_case": source,
        "gauge_case": target,
        "report_id": key(row),
        "violations": failures,
    }


def challenge(program, spec, manifest, root):
    rows = []
    for axis, i, j in _contrasts([r["values"] for r in manifest]):
        trials = []
        for source, target in ((i, j), (j, i)):
            result = _challenge(program, spec, manifest, root, source, target)
            trials.append(result)
            if result["violations"]:
                break
        rows.append(
            {
                "parameter": axis,
                "trials": trials,
                "detected": bool(result["violations"]),
            }
        )
    if not rows:
        raise ValueError("no parameter challenges")
    write(root / "parameter-challenges.json", rows)
    return rows
