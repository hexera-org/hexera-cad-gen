"""Verifier-guided local search. Only the public design and agent gauges enter."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from math import fsum, isclose, isfinite

from .. import privacy
from ..cases import measurement_key
from ..isolation import ENV, kernel
from ..recheck import stable_step
from ..run import write
from ..strict import key, loads
from . import attachment, edits, finishing, milling
from .language import FeatureError, gauges, lower
from .shortlist import changes, variables_for


def patch(previous, steps):
    if not previous or not isinstance(steps, list) or not steps:
        raise ValueError("empty edit")
    indexed = {s["id"]: s for s in previous}
    replacements = {s["id"]: s for s in steps}
    if len(replacements) != len(steps):
        raise ValueError("duplicate edit")
    indexed.update(replacements)
    return list(indexed.values())


def settings(params):
    """Nominal then deterministic farthest-first in normalized parameter space."""
    names = sorted(params)
    axes = [params[k] for k in names]
    scales = [max(axis) - min(axis) or 1 for axis in axes]

    def distance(a, b):
        return fsum(((x - y) / s) ** 2 for x, y, s in zip(a, b, scales, strict=True))

    pool = list(product(*axes))
    selected = [pool.pop(0)]
    while pool and len(selected) < 3:
        point = max(pool, key=lambda p: min(distance(p, q) for q in selected))
        selected.append(point)
        pool.remove(point)
    return [dict(zip(names, p, strict=True)) for p in selected]


def _errors(row, ids, access):
    checks = row.get("checks") or {}
    required = {
        "single_solid",
        "closed_incidence",
        "roundtrip",
        "envelope",
        "effective_steps",
        "wall_screen",
        *ids,
    }
    if (
        not required <= checks.keys()
        or row["status"] not in ("pass", "fail")
        or any(
            c["status"] != "pass"
            for k, c in checks.items()
            if k not in ids and k != "billet_milling"
        )
    ):
        raise ValueError("unverified or structural error")
    errors = {}
    for name in ids:
        gauge = checks[name]
        if gauge["status"] not in ("pass", "fail"):
            raise ValueError("unmeasured gauge")
        volume = gauge["violation_mm3"]
        fraction = volume / gauge["fixture_mm3"]
        if (
            not isfinite(fraction)
            or not 0 <= fraction <= 1.000001
            or gauge["fixture_mm3"] <= 0
            or (gauge["status"] == "pass") != (volume == 0)
        ):
            raise ValueError("bad gauge fraction")
        errors[name] = fraction
    if access is not None:
        report = checks["billet_milling"]
        if report["status"] not in ("pass", "fail"):
            raise ValueError("unverified access")
        sealed = report["sealed_cavities"]
        errors["sealed_cavities"] = int(sealed > 0)
        for item in access["access"]:
            # A sealed void stops route measurement. Never rank a change to
            # unmeasured access as an improvement on a known incumbent.
            if sealed:
                raise ValueError("cannot compare access on sealed parts")
            target = report["targets"][item["id"]]
            if target["status"] not in ("pass", "fail"):
                raise ValueError("indeterminate approach")
            errors["access:" + item["id"]] = int(target["status"] == "fail")
        if access["access"] and access["max_directions"] < 6:
            # An unreachable target already counts as a defect. Reserve this
            # additional penalty for a proven conflict between clear choices.
            lower = report["directions"]["lower_bound"]
            errors["direction_limit"] = int(
                lower is not None and lower > access["max_directions"]
            )
    if (row["status"] == "pass") != (not any(errors.values())):
        raise ValueError("inconsistent gauge verdict")
    return errors


def fit(previous, action, public, root, measure):
    privacy.check_payload(action)
    space = variables_for(previous, action["variables"])
    grid = settings(public["parameters"])
    regions = action["regions"]
    if not regions:
        raise ValueError("empty fit objective")
    for values in grid:
        gauges(regions, values, preview=True)
    work = root / "screen"
    work.mkdir(mode=0o700)
    write(
        work / "space.json",
        {
            "program": previous,
            "variables": action["variables"],
            "grid": grid,
            "bounds": public["bounds"],
            "regions": regions,
        },
    )
    try:
        subprocess.run(
            kernel(work, "cad.shortlist"),
            check=True,
            timeout=15,
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        ranking = loads((work / "top.json").read_bytes())
    except (OSError, ValueError, subprocess.SubprocessError):
        return previous, {"selected": 0, "status": "unverified", "screen_failed": True}
    if not 1 <= len(ranking["top"]) <= 3:
        return previous, {"selected": 0, "status": "unverified", "screen": ranking}
    patches = [changes(previous, space, s["indices"]) for s in ranking["top"]]
    chosen, feedback = search(
        previous,
        {**action, "patches": patches},
        public,
        root,
        measure,
        fixed_rails=previous[-1]["op"] in finishing.OPS,
    )
    feedback["screen"] = ranking
    privacy.check_payload(feedback)
    return chosen, feedback


def _preview_solid(folder, row, program, values, bounds, regions, access, confirm):
    preview = folder / "preview"
    report = loads((preview / "report.json").read_bytes())
    expected = {
        "steps": lower(program, values)[0],
        "values": values,
        "spec": {"bounds": bounds, "regions": gauges(regions, values, preview=True)},
        "billet_milling": access,
    }
    if (
        report["case_id"] != key(expected)
        or key(row["facts"]) != key(report["facts"])
        or report["status"] != row["status"]
        or report["crosscheck"]["status"] != "consistent"
    ):
        raise ValueError("changed repair preview")
    if row["status"] == "pass":
        return confirm({"id": "preview", **expected}, report, folder)
    data = stable_step(edits._step(preview / "part.step"))
    if attachment.digest(data) != report["step_sha256"]:
        raise ValueError("changed incumbent STEP")
    return data


def _difference(before, after, original, candidate, policy, folder):
    """Measure removal directly. A mass delta alone cannot exclude gains elsewhere."""
    report = edits.compare(before, after, policy)
    edits._validate(report, policy)
    write(folder / "difference.json", report)
    for data, row, side in ((before, original, "before"), (after, candidate, "after")):
        if attachment.digest(data) != report[side + "_sha256"] or not isclose(
            report[side + "_mm3"],
            row["facts"]["volume_mm3"],
            rel_tol=1e-8,
            abs_tol=1e-7,
        ):
            raise ValueError("unbound repair difference")
    return report


def search(previous, action, public, root, measure, *, fixed_rails=False, confirm=None):
    patches = action["patches"]
    regions = action["regions"]
    if (
        not previous
        or not isinstance(patches, list)
        or not 1 <= len(patches) <= 3
        or not regions
    ):
        raise ValueError("need an incumbent, patches and gauges")
    privacy.check_payload(action)
    policy = None
    if "removal_windows" in action:
        policy = edits.policy(
            {
                "windows": action["removal_windows"],
                "mode": "remove",
                "minimum_change_mm3": 1e-8,
            }
        )
        tooling = action.get("billet_milling")
        if (
            confirm is None
            or not isinstance(tooling, dict)
            or not tooling.get("access")
        ):
            raise ValueError("local removal needs machining targets")
    grid = settings(public["parameters"])
    inspection = {k: action[k] for k in ("billet_milling",) if k in action}
    access = [
        milling.contract(inspection["billet_milling"], values, public["bounds"])
        if inspection
        else None
        for values in grid
    ]
    targets = [
        ["region:" + g["id"] for g in gauges(regions, values, preview=True)]
        for values in grid
    ]
    incumbents = []
    originals = []

    def evaluate_branch(item):
        index, changeset = item
        folder = root / f"branch-{index}"
        folder.mkdir()
        trial = {"index": index, "eligible": False}
        rows = []
        errors = []
        removed = []
        signatures = set()
        try:
            program = patch(previous, changeset) if index else previous
            trial["program_id"] = key(program)
            write(folder / "source.json", program)
            for i, (values, ids) in enumerate(zip(grid, targets, strict=True)):
                trial["case"] = i
                if index:
                    lower(program, values, require_all=True)
                case = folder / f"setting-{i}"
                case.mkdir()
                row = measure(
                    program, public["bounds"], values, regions, case, **inspection
                )
                rows.append(row)
                errors.append(_errors(row, ids, access[i]))
                if policy is not None:
                    if index and row["status"] != "pass":
                        trial["failed"] = [
                            name
                            for name, c in row["checks"].items()
                            if c["status"] != "pass"
                        ][:6]
                        return trial, None, [], []
                    solid = _preview_solid(
                        case,
                        row,
                        program,
                        values,
                        public["bounds"],
                        regions,
                        access[i],
                        confirm,
                    )
                    if index:
                        before, original = originals[i]
                        diff = _difference(before, solid, original, row, policy, case)
                        if diff["status"] != "pass":
                            trial["removal_status"] = diff["status"]
                            trial["added_mm3"] = diff["added"]["volume_mm3"]
                            trial["outside_mm3"] = diff["outside_mm3"]
                            return trial, None, [], []
                        removed.append(diff["removed"]["volume_mm3"])
                    else:
                        originals.append((solid, row))
                if fixed_rails:
                    report = loads((case / "preview/report.json").read_bytes())
                    trace = report["trace"]
                    finishing.validate_sequence(
                        lower(program, values)[0],
                        trace,
                        report["checks"]["edge_finish"],
                    )
                    if "stages" in report["checks"]["edge_finish"]:
                        finishing.confirm_artifacts(
                            case / "preview", report["checks"]["edge_finish"]
                        )
                    frames = [
                        step["selected_edges"]
                        for step in trace
                        if step["op"] in finishing.OPS
                    ]
                    if not index:
                        incumbents.append(frames)
                    elif key(frames) != key(incumbents[i]):
                        trial["selection_changed"] = True
                        raise ValueError("finish fit changed edge selection")
                signatures.add(measurement_key(row["facts"]))
            del trial["case"]
            if removed:
                trial["removed_mm3"] = removed
            if index and len(signatures) != len(grid):
                trial["indistinguishable_edits"] = True
            else:
                return trial, program, rows, errors
        except FeatureError as exc:
            trial.update(source_index=exc.index, code=exc.code, **exc.details)
        except (OSError, subprocess.SubprocessError):
            if policy is None:
                raise
            trial["removal_status"] = "unverified"
        except (
            ValueError,
            KeyError,
            TypeError,
            ArithmeticError,
            IndexError,
            RecursionError,
        ):
            trial["invalid_or_unverified"] = True
            if policy is not None:
                trial["removal_status"] = "unverified"
            if rows and len(rows) > trial.get("case", 0):
                trial["failed"] = [
                    k
                    for k, c in (rows[-1].get("checks") or {}).items()
                    if c["status"] != "pass"
                ][:6]
        return trial, None, [], []

    # Establish a complete baseline (including fixed rails) before launching
    # alternatives. A failed incumbent must never trigger speculative work.
    incumbent = evaluate_branch((0, None))
    baseline_trial, _, _, baseline = incumbent
    if not baseline:
        return previous, {
            "status": "unverified",
            "selected": 0,
            "settings": grid,
            "trials": [baseline_trial],
        }
    if len(patches) == 1:
        challengers = [evaluate_branch((1, patches[0]))]
    else:
        with ThreadPoolExecutor(max_workers=len(patches)) as pool:
            challengers = list(pool.map(evaluate_branch, enumerate(patches, 1)))

    # Fold in source order, never in completion order. The incumbent wins
    # ties, then the lowest original patch index, just as in serial search.
    trials = []
    best = None
    for trial, program, rows, errors in [incumbent, *challengers]:
        trials.append(trial)
        if program is None:
            continue
        regressions = [
            {"setting": i, "gauge": k}
            for i, case_errors in enumerate(errors)
            for k, error in case_errors.items()
            if error > baseline[i][k]
        ]
        fractions = [e for values in errors for e in values.values()]
        score = (sum(e > 0 for e in fractions), max(fractions), fsum(fractions))
        trial.update(
            eligible=not regressions,
            regressions=regressions[:6],
            score=list(score),
            fractions=errors,
        )
        rank = score
        if policy is not None:
            amounts = trial.get("removed_mm3", [0])
            rank = (*score, max(amounts), fsum(amounts))
        if not regressions and (best is None or rank < best):
            best, chosen, selected, observations = rank, program, trial["index"], rows
    # Report the selected branch's worst setting, not just a passing nominal.
    worst = max(
        range(len(grid)), key=lambda i: max(trials[selected]["fractions"][i].values())
    )
    feedback = {
        **observations[worst],
        "selected": selected,
        "trials": trials,
        "settings": grid,
        "requested_regions": regions,
    }
    privacy.check_payload(feedback)
    return chosen, feedback
