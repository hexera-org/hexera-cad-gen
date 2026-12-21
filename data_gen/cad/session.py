"""Reference-free offline design sessions. Only the final evaluator sees the task."""

import subprocess
import sys
from copy import deepcopy
from hashlib import sha256
from itertools import product
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import author, privacy
from ..cases import measurement_key
from ..inspect import requirements
from ..program import compile_steps, identifier, number
from ..recheck import stable_step
from ..run import attempt, write
from ..strict import key, loads

TOOLS = (
    "Choose the architecture and return one JSON action per turn. "
    'Start with {"tool":"build","program":[{"id":"stock","op":"add","shape":[...]}]}. '
    "Use 1..64 steps; first add, then add or cut. Unique lowercase identifiers. "
    + author.PRIMITIVES
    + "Build replaces the whole design. To change named steps or append new ones, use "
    '{"tool":"edit","steps":[...]} with complete steps. To measure again use {"tool":"inspect"}. '
    "Any of these may include values (complete parameter assignment) and regions "
    '(up to 16 of {"id":"clearance","expect":"void" or "material","shape":[...]}). '
    "Bounds are required exact [xmin,ymin,zmin,xmax,ymax,zmax]. Aim for one solid. "
    "Check functional requirements yourself. A preview is not acceptance. "
    'Return {"tool":"submit"} to freeze the last design for independent evaluation.'
)


def fields(obj, required, optional=()):
    if (
        not isinstance(obj, dict)
        or not set(required) <= obj.keys()
        or obj.keys() - set(required) - set(optional)
    ):
        raise ValueError("invalid fields")


def measure(program, bounds, values, regions, root):
    if not isinstance(values, dict) or len(values) > 6:
        raise ValueError("invalid values")
    for name, value in values.items():
        identifier(name)
        number(value)
    if not isinstance(regions, list) or len(regions) > 16:
        raise ValueError("invalid gauges")
    if regions:
        requirements({"bounds": bounds, "regions": regions}, values)
    elif (
        not isinstance(bounds, list)
        or len(bounds) != 6
        or any(
            number(a) >= number(b) for a, b in zip(bounds[:3], bounds[3:], strict=True)
        )
    ):
        raise ValueError("invalid envelope")
    case = {
        "id": "preview",
        "steps": compile_steps(program, values),
        "values": values,
        "spec": {"bounds": bounds, "regions": regions},
    }
    row = attempt(case, root, 30, preview=True)
    return privacy.observations(
        {
            "status": row["status"],
            "values": values,
            "facts": row.get("facts"),
            "checks": row.get("checks"),
            "delta_mm3": [s["delta_mm3"] for s in row.get("trace", [])],
            "ineffective_indices": [
                i for i, s in enumerate(row.get("trace", [])) if not s["effective"]
            ],
        }
    )


def act(action, previous, public, root):
    tool = action["tool"]
    extra = {"build": ["program"], "edit": ["steps"], "inspect": []}[tool]
    fields(action, ["tool", *extra], ["regions", "values"])
    program = action.get("program", previous)
    if tool == "edit":
        steps = action["steps"]
        if not previous or not isinstance(steps, list) or not steps:
            raise ValueError("empty edit")
        indexed = {s["id"]: s for s in previous}
        changes = {s["id"]: s for s in steps}
        if len(changes) != len(steps):
            raise ValueError("duplicate edit")
        indexed.update(changes)
        program = list(indexed.values())
    params = public["parameters"]
    values = action.get("values", {k: v[0] for k, v in params.items()})
    fields(values, params)
    if any(number(v) not in params[k] for k, v in values.items()):
        raise ValueError("outside public grid")
    privacy.check_payload(program)
    result = measure(program, public["bounds"], values, action.get("regions", []), root)
    result["requested_regions"] = action.get("regions", [])
    privacy.check_payload(result)
    return program, result


def validate(task):
    fields(task, ["schema", "public", "private"])
    public = task["public"]
    fields(public, ["brief", "parameters", "bounds"])
    if (
        task["schema"] != "data-gen/task/1"
        or not isinstance(public["brief"], str)
        or not public["brief"].strip()
    ):
        raise ValueError("invalid task")
    privacy.check_payload(public)
    params = public["parameters"]
    if not isinstance(params, dict) or len(params) > 6:
        raise ValueError("invalid parameters")
    for name, axis in params.items():
        identifier(name)
        if (
            not isinstance(axis, list)
            or not 1 <= len(axis) <= 8
            or len(set(map(number, axis))) != len(axis)
        ):
            raise ValueError("invalid axis")
    if prod(map(len, params.values())) > 64:
        raise ValueError("too many assignments")
    fields(
        task["private"],
        ["regions"],
        ["openings", "topology", "rectangular_pocket", "coaxial_taper"],
    )
    spec = {"bounds": public["bounds"], **task["private"]}
    grid = [dict(zip(params, vals, strict=True)) for vals in product(*params.values())]
    for values in grid:
        requirements(spec, values)
    return grid, spec


def evaluate(program, grid, spec, root):
    used = {v[1:] for step in program for v in step["shape"][1:] if isinstance(v, str)}
    if used != set(grid[0]):
        raise ValueError("unused editable parameter")
    seen = set()
    for i, values in enumerate(grid):
        case = {
            "id": f"check-{i}",
            "steps": compile_steps(program, values),
            "values": values,
            "spec": spec,
        }
        row = attempt(case, root, 30)
        if row["status"] != "pass":
            return {
                "status": "rejected" if row["status"] == "fail" else "unverified",
                "checked": i + 1,
            }
        signature = measurement_key(row["facts"])
        if signature in seen:
            return {"status": "indistinguishable_edits", "checked": i + 1}
        seen.add(signature)
    step = stable_step((root / "check-0" / "part.step").read_bytes())
    (root / "model.step").write_bytes(step)
    return {
        "status": "passed_checks",
        "checked": len(grid),
        "step_sha256": sha256(step).hexdigest(),
    }


def run(task, root, propose, identity, turns=10):
    task = deepcopy(task)
    grid, spec = validate(task)
    if not 2 <= turns <= 24 or not identity.strip():
        raise ValueError("invalid session")
    root.mkdir(mode=0o700)
    write(root / "task.json", task)
    record = {
        "evaluation_id": key(task),
        "declared_author": identity,
        "budget": turns,
        "turns": 0,
        "status": "incomplete",
        "qualified_parent": False,
    }

    def save(**updates):
        record.update(updates)
        write(root / "result.json", record)
        return record

    save()
    public = task["public"]
    program = []
    feedback = {}
    for turn in range(1, turns + 1):
        folder = root / f"turn-{turn}"
        folder.mkdir()
        request = {
            "instructions": TOOLS,
            "brief": public["brief"],
            "parameters": public["parameters"],
            "spec": {"bounds": public["bounds"]},
            "previous": program,
            "feedback": {**feedback, "calls_remaining": turns - turn + 1},
        }
        privacy.check_request("author", request)
        write(folder / "request.json", request)
        save(turns=turn)
        try:
            action = propose(deepcopy(request))
            write(folder / "action.json", action)
            if action == {"tool": "submit"} and program:
                break
            program, feedback = act(action, program, public, folder)
        except (OSError, subprocess.SubprocessError) as exc:
            return save(status="adapter_error", error=type(exc).__name__)
        except (
            ValueError,
            KeyError,
            TypeError,
            OverflowError,
            RecursionError,
            privacy.Halt,
        ):
            feedback = {"invalid_action": True}
        write(folder / "observation.json", feedback)
    else:
        return save(status="exhausted")
    write(root / "submission.json", {"program": program, **public})
    save(program_id=key(program))
    try:
        result = evaluate(program, grid, spec, root)
    except (ValueError, TypeError, OverflowError):
        return save(status="invalid_submission")
    return save(**result)


def dispatch(args, caller):
    probe = args.command == "cad-probe"
    path = caller / (args.request if probe else args.task)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("invalid input")
    data = loads(path.read_bytes())
    if probe:
        fields(data, ["program", "bounds"], ["values", "regions"])
        with TemporaryDirectory() as tmp:
            return measure(
                data["program"],
                data["bounds"],
                data.get("values", {}),
                data.get("regions", []),
                Path(tmp),
            )
    if args.command == "cad-openai":
        from ..live import pilot

        return pilot(
            data,
            caller / args.directory,
            args.turns,
            args.approve_cents,
            args.send_public_design,
        )
    argv = args.adapter_argv
    if not argv or any(
        Path(a).is_absolute() and Path(a).is_file() and path.samefile(a) for a in argv
    ):
        raise ValueError("invalid adapter mounts")
    for tree in ("/usr", sys.prefix, sys.base_prefix):
        if path.resolve().is_relative_to(Path(tree).resolve()):
            raise ValueError("task inside shared runtime")
    directory = caller / args.directory
    if any(
        directory.resolve().is_relative_to(Path(tree).resolve())
        for tree in ("/usr", sys.prefix, sys.base_prefix)
    ):
        raise ValueError("session inside shared runtime")
    return run(
        data,
        directory,
        lambda req: author.adapter(argv, req, 120),
        args.author,
        args.turns,
    )
