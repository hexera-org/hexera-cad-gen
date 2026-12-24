"""One-shot parametric repair and generation pilots on synthetic designs only."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger, privacy, responses
from data_gen.cad import astra, critic, edits, handoff, history, recipes, session
from data_gen.isolation import ROOT
from data_gen.recheck import stable_step
from data_gen.strict import key, loads

from . import astra_pilot, grid_cases, mechanical_vision

INSTRUCTIONS = (
    "Audit the editable CAD draft (mm) against the brief for ALL parameter combinations, not just the nominal images. "
    "Each parameter list starts with its nominal value. A draft may already be correct, or may have several errors. "
    'Return one JSON object: {"tool":"submit"} to leave a correct draft unchanged, or {"tool":"edit","steps":[...]} with only changed features. '
    'Each feature is a complete replacement by id, or use a new id to append. Format: {"id":"a","op":"cut","shape":["z",x,y,z,length,radius]}. '
    'Allowed operations add and cut. Box: ["box",x,y,z,dx,dy,dz] from minimum corner. Cylinder: ["y",x,y,z,length,radius] along positive x, y or z as named. '
    'Optional repeat field is a positive integer or "$count"; idx starts at zero in repeated features. Numbers, "$name", or formulas like "=pitch*cos(90*idx)" with bare names, arithmetic and degree sin/cos are allowed. '
    "Keep unrelated geometry. Preserve parameter behavior. No code or explanation."
)
RULE = "Exact STEP solid and no change outside the repair window at every assignment, plus history replay. Controls must submit unchanged. No retries."

AUTHOR = (
    "Construct one editable solid CAD model in mm meeting the entire brief and all parameter combinations. "
    'Return one JSON object {"tool":"build","program":[...]} without comments. Each feature is {"id":"stock","op":"add","shape":[...]}. '
    'Use unique lowercase snake_case ids. First add material, then use add or cut operations in order. Box ["box",x,y,z,dx,dy,dz] starts at minimum corner. '
    'Cylinder ["z",x,y,z,length,radius] starts at the indicated center and extends along positive z. Also supports "x" and "y". These are the only primitives. '
    'Bounds are exact [xmin,ymin,zmin,xmax,ymax,zmax]. Use every parameter. Each number may also be a string "$name" or formula "=2*name+1" with bare names, + - * / parentheses, sin and cos in degrees. '
    'Use optional feature field "repeat" with an integer or "$name" to repeat a feature with zero-based idx in formulas. No redundant operations.'
)
BUILD_RULE = "Exact STEP solid at four public and five withheld settings, plus full-grid checks and construction replay. No retries."


def _generation_body(row):
    data = row["public"]
    privacy.check_payload(data)
    return {
        "model": astra.MODEL,
        "store": False,
        "stream": False,
        "tools": [],
        "truncation": "disabled",
        "service_tier": "default",
        "reasoning": {"effort": "low"},
        "instructions": AUTHOR,
        "input": "Build from this public JSON brief: "
        + json.dumps(data, sort_keys=True, separators=(",", ":")),
        "metadata": {"data_gen_request": key(["generation-v1", data, AUTHOR])},
        "max_output_tokens": astra_pilot.OUTPUT_CAP,
        "text": {"format": {"type": "json_object"}},
    }


def expanded(row):
    axes = {
        name: [*levels, row["hidden"][name]]
        for name, levels in row["public"]["parameters"].items()
    }
    return {**row, "public": {**row["public"], "parameters": axes}}


def grid(row):
    axes = row["public"]["parameters"]
    return [dict(zip(axes, values, strict=True)) for values in product(*axes.values())]


def _make(row, program, values, root):
    root.mkdir()
    report = session.measure(program, row["public"]["bounds"], values, [], root)
    if (
        report["status"] != "pass"
        or not report.get("facts")
        or report["checks"]["single_solid"]["status"] != "pass"
        or report["ineffective_indices"]
    ):
        raise ValueError("invalid preview")
    return root / "preview/part.step"


def _body(row, step):
    public = row["public"]
    panels = (
        ["front", "back", "upper_front_right"]
        if row["family"] == "fork"
        else ["top", "bottom", "upper_front_right"]
    )
    _, request = mechanical_vision.vision(step, public["brief"], panels)
    wire = astra.transport_body(astra.body(request))
    data = {**public, "columns": panels, "program": row["draft"]}
    privacy.check_payload(data)
    wire["input"][0]["content"][0]["text"] = json.dumps(
        data, sort_keys=True, separators=(",", ":")
    )
    wire["instructions"] = INSTRUCTIONS
    wire["metadata"] = {
        "data_gen_request": key(["parametric-v1", wire["input"], INSTRUCTIONS])
    }
    return wire


def _prepare(row):
    with TemporaryDirectory() as tmp:
        step = _make(row, row["draft"], grid(row)[0], Path(tmp) / "nominal")
        return _body(row, step)


def prepare(*, generate=False):
    # Always rebuild the wire from trusted source, never a user-supplied packet.
    if generate:
        rows = grid_cases.generation()
        bodies = list(map(_generation_body, rows))
    else:
        rows = grid_cases.cases()
        with ThreadPoolExecutor(max_workers=4) as pool:
            bodies = list(pool.map(_prepare, rows))
    if len({b["metadata"]["data_gen_request"] for b in bodies}) != len(rows):
        raise ValueError("duplicate draft")
    plan = {
        "schema": "grid-generation/1" if generate else "grid-repair/1",
        "cases_id": key(rows),
        "rule": BUILD_RULE if generate else RULE,
        "limits": {**astra_pilot.LIMITS, "calls": len(rows)},
        "wires": list(map(key, bodies)),
    }
    return rows, bodies, plan


def _baseline(row):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        if "hidden" in row:
            extended = expanded(row)
            assignments = grid(extended)
            if not _replay(extended, row["reference"], root / "ref"):
                raise ValueError("invalid reference history")
            return assignments
        residuals = []
        for i, values in enumerate(grid(row)):
            ref = _make(row, row["reference"], values, root / f"ref{i}")
            original = _make(row, row["draft"], values, root / f"draft{i}")
            comparison = edits.compare_files(original, ref, row["scope"])
            if comparison["status"] != "pass":
                raise ValueError(f"invalid scope: {row['family']}")
            residuals.append(comparison["symmetric_difference_mm3"])
        category = (
            "visible" if residuals[0] else "latent" if any(residuals) else "control"
        )
        if category != row["kind"]:
            raise ValueError(
                f"incorrect challenge: {row['family']} {row['kind']} {residuals}"
            )
        return residuals


def freeze(root, *, generate=False):
    if root.resolve().is_relative_to(ROOT):
        raise ValueError("external directory required")
    root.mkdir(mode=0o700)
    rows, _, plan = prepare(generate=generate)
    with ThreadPoolExecutor(max_workers=4) as pool:
        baseline = list(pool.map(_baseline, rows))
    ledger.durable(root / "baseline.json", baseline)
    ledger.durable(root / "plan.json", {**plan, "baseline_id": key(baseline)})
    return {
        "cases": len(rows),
        "settings": sum(map(len, baseline)),
        "plan": key({**plan, "baseline_id": key(baseline)}),
    }


def _load(root):
    if root.resolve().is_relative_to(ROOT):
        raise ValueError("external directory required")
    recipes.private(root)
    plan = loads(critic._artifact(root, "plan.json"))
    baseline = loads(critic._artifact(root, "baseline.json"))
    rows, bodies, reconstructed = prepare(
        generate=plan.get("schema") == "grid-generation/1"
    )
    if key(plan) != key({**reconstructed, "baseline_id": key(baseline)}):
        raise ValueError("changed grid pilot")
    return rows, bodies, plan, baseline


def candidate(row, action):
    if "hidden" in row:
        if not isinstance(action, dict) or action.get("tool") != "build":
            raise ValueError("expected a complete build")
        handoff._validate_edit(action, [], row["public"])
        program = action["program"]
    else:
        if action == {"tool": "submit"}:
            return row["draft"]
        if not isinstance(action, dict) or action.get("tool") != "edit":
            raise ValueError("not a feature edit")
        handoff._validate_edit(action, row["draft"], row["public"])
        program = session.patch(row["draft"], action["steps"])
    if any(
        step["op"] not in ("add", "cut")
        or step["shape"][0] not in ("box", "x", "y", "z")
        for step in program
    ):
        raise ValueError("unsupported primitive")
    return program


def _verify(entries, rows, bodies):
    if len({c["provider_id"] for c in entries}) != len(entries):
        raise ValueError("duplicate pilot receipt")
    for i, entry in enumerate(entries):
        astra_pilot._verify_call(entry, bodies[i], ["grid", i], "author")
        if entry["action"] is not None:
            candidate(rows[i], entry["action"])


def run(root, *, consent, cents, finish=False):
    if consent is not True or type(cents) is not int or cents != 200:
        raise ValueError("explicit 200-cent consent required")
    rows, bodies, plan, _ = _load(root)
    output = root / "inference"
    if finish:
        recipes.private(output)
    with ledger.session(output, plan, resume=finish) as book:
        calls = book.state["calls"]
        if finish:
            if len(calls) != 1 or book.usage()["unknown"] or "action" not in calls[0]:
                raise ledger.Halt("expected one settled canary")
            _verify(calls, rows, bodies)
        for i in range(1, len(rows)) if finish else range(1):
            reply, entry = astra_pilot.metered(book, "grid", i, bodies[i], "author")
            try:
                action = responses.message_json(reply)
                candidate(rows[i], action)
            except (
                ledger.Halt,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                ArithmeticError,
                RecursionError,
            ):
                # An unusable answer is a scored failure, never a free retry.
                action = None
            entry["action"] = action
            ledger.checkpoint(book.path, book.state)
            print(json.dumps(book.usage()), flush=True)
        if finish:
            book.state["result"] = {"predictions_id": key(calls)}
            ledger.checkpoint(book.path, book.state)


def _setting(row, program, values, root):
    ref = _make(row, row["reference"], values, root / "ref")
    try:
        trial = _make(row, program, values, root / "trial")
    except (ValueError, ArithmeticError, TypeError, KeyError, IndexError):
        return {"values": values, "status": "invalid"}
    error = edits.compare_files(ref, trial, {})
    if error["status"] != "pass":
        return {"values": values, "status": "unverified"}
    residual = error["symmetric_difference_mm3"]
    result = {
        "values": values,
        "residual_mm3": residual,
        "status": "fail" if residual else "pass",
    }
    if "draft" in row:
        original = _make(row, row["draft"], values, root / "original")
        delta = edits.compare_files(original, trial, row["scope"])
        if delta["status"] != "pass":
            result["status"] = delta["status"]
        result["outside_mm3"] = delta["outside_mm3"]
    return result


def _replay(row, program, root, *, compared=None):
    task = {
        "schema": "data-gen/task/1",
        "public": row["public"],
        "private": {"regions": grid_cases.gauges(row["family"])},
    }
    assignments, spec = session.validate(task)
    if assignments != grid(row):
        raise ValueError("inconsistent verification grid")
    root.mkdir()
    try:
        result = session.evaluate(
            program, assignments, spec, root, public=row["public"]
        )
    except (ValueError, ArithmeticError):
        return False
    if result["status"] != "passed_checks":
        return False
    # Bind the independent gauge run to the exact geometry compared with
    # the reference. Only the exporter timestamp may change on rebuild.
    if compared is not None:
        for i in range(len(assignments)):
            preview = compared / str(i) / "trial/preview/part.step"
            check = root / f"check-{i}/part.step"
            if stable_step(preview.read_bytes()) != stable_step(check.read_bytes()):
                raise ValueError("geometry changed during grid replay")
    record = history.recover(root / "model.step", replay=True)["history"]
    return (
        record["source"]["program"] == program
        and [s["values"] for s in record["tested_settings"]] == assignments
    )


def evaluate(row, action, *, models=None):
    result = {
        "family": row["family"],
        "kind": row.get("kind", "generation"),
        "tool": action and action["tool"],
        "passed": False,
        "settings": [],
        "replayed": False,
    }
    if action is None:
        return result
    program = candidate(row, action)
    public_grid = grid(row)
    if "hidden" in row:
        row = expanded(row)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for i, values in enumerate(grid(row)):
            work = root / str(i)
            work.mkdir()
            setting = _setting(row, program, values, work)
            if "hidden" in row:
                setting["withheld"] = values not in public_grid
            result["settings"].append(setting)
        exact = all(s["status"] == "pass" for s in result["settings"])
        if exact:
            result["replayed"] = _replay(row, program, root / "check", compared=root)
        result["passed"] = result["replayed"] and (
            result["kind"] != "control" or action["tool"] == "submit"
        )
        if models is not None and result["passed"]:
            name = row["family"] + "-" + result["kind"] + ".step"
            for suffix in ("", ".json"):
                with (models / (name + suffix)).open("xb") as stream:
                    stream.write(
                        (root / "check" / ("model.step" + suffix)).read_bytes()
                    )
    return result


def predictions(root):
    rows, bodies, plan, baseline = _load(root)
    output = root / "inference"
    recipes.private(output)
    state = ledger.restore(output / "ledger.json")
    calls = state["calls"]
    if (
        state["plan"] != key(plan)
        or state["limits"] != plan["limits"]
        or len(calls) != len(rows)
        or state["result"] != {"predictions_id": key(calls)}
    ):
        raise ValueError("incomplete or unbound predictions")
    _verify(calls, rows, bodies)
    return rows, plan, baseline, calls


def score(root, *, models=None):
    rows, plan, baseline, calls = predictions(root)
    if models is not None:
        if models.resolve().is_relative_to(ROOT) or models.resolve().is_relative_to(
            root.resolve()
        ):
            raise ValueError("new external models directory required")
        models.mkdir(mode=0o700)
    with TemporaryDirectory() as tmp:
        staging = Path(tmp) if models is not None else None
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [
                pool.submit(evaluate, row, entry["action"], models=staging)
                for row, entry in zip(rows, calls, strict=True)
            ]
            results = [job.result() for job in jobs]
        summary = _report(root, rows, plan, baseline, calls, results)
        if models is not None:
            for path in staging.glob("*.step"):
                history.recover(path, replay=True)
            for path in staging.iterdir():
                with (models / path.name).open("xb") as stream:
                    stream.write(path.read_bytes())
        return summary


def _report(root, rows, plan, baseline, calls, results):
    if plan["schema"] == "grid-generation/1":
        summary = {
            "generated": sum(r["passed"] for r in results),
            "withheld_passed": sum(
                s["withheld"] and s["status"] == "pass"
                for r in results
                for s in r["settings"]
            ),
            "withheld_total": sum(len(grid(expanded(r))) - len(grid(r)) for r in rows),
        }
    else:
        summary = {
            kind: sum(r["passed"] and r["kind"] == kind for r in results)
            for kind in ("visible", "latent", "control")
        }
        summary["before"] = sum(x == 0 for values in baseline for x in values)
    summary.update(
        settings=sum(map(len, baseline)),
        after=sum(s["status"] == "pass" for r in results for s in r["settings"]),
        replayed=sum(r["replayed"] for r in results),
        invalid_outputs=sum(r["tool"] is None for r in results),
    )
    report = {
        "summary": summary,
        "rows": results,
        "plan": key(plan),
        "predictions_id": key(calls),
    }
    destination = root / "score.json"
    if destination.exists():
        if key(loads(critic._artifact(root, "score.json"))) != key(report):
            raise ValueError("replay disagrees with frozen score")
    else:
        ledger.durable(destination, report)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("freeze", "freeze-build", "canary", "finish", "score")
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("--approve-cents", type=int)
    parser.add_argument(
        "--models",
        type=Path,
        help="score only: save passing STEP models and editable histories in a new directory",
    )
    parser.add_argument("--send-synthetic-drafts", action="store_true")
    args = parser.parse_args()
    if args.models is not None and args.action != "score":
        parser.error("--models is offline and only valid with score")
    if args.action in ("freeze", "freeze-build"):
        print(
            json.dumps(freeze(args.directory, generate=args.action == "freeze-build"))
        )
    elif args.action == "score":
        print(json.dumps(score(args.directory, models=args.models)))
    else:
        run(
            args.directory,
            consent=args.send_synthetic_drafts,
            cents=args.approve_cents,
            finish=args.action == "finish",
        )
