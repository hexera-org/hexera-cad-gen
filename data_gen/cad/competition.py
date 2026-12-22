"""Independent starts on one frozen task. Compare geometry, not program IDs."""

import math
import subprocess
from copy import deepcopy
from itertools import combinations

import numpy as np

from ..recheck import stable_step
from ..run import write
from ..strict import key, loads
from . import attachment, edits, history, overlap, session
from .fingerprints import signature


def budgets(turns, count):
    if (
        type(count) is not int
        or not 1 <= count <= 4
        or type(turns) is not int
        or not 2 * count <= turns <= 24
    ):
        raise ValueError("require two or more author turns per candidate")
    base, extra = divmod(turns, count)
    return [base + int(i < extra) for i in range(count)]


def _read(folder, result, grid):
    for name in (
        "task.json",
        "evidence.json",
        "origin.json",
        "parameter-challenges.json",
    ):
        path = folder / name
        if path.is_symlink() or (
            path.exists()
            and (not path.is_file() or path.stat().st_size > attachment.LIMIT)
        ):
            raise ValueError("invalid evidence file")
    evidence = loads((folder / "evidence.json").read_bytes())
    recovered = history.recover(folder / "model.step", replay=True)
    record = recovered["history"]
    if (
        key(evidence) != result["evidence_id"]
        or recovered["step_sha256"] != result["step_sha256"]
        or evidence["released_step_sha256"] != result["step_sha256"]
        or record["design_id"] != result["design_id"]
        or evidence["program_id"] != key(record["source"]["program"])
        or key(loads((folder / "task.json").read_bytes())) != result["evaluation_id"]
        or [row["values"] for row in evidence["grid"]] != grid
        or [row["values"] for row in record["tested_settings"]] != grid
        or record["geometry_step_sha256"] != evidence["grid"][0]["step_sha256"]
    ):
        raise ValueError("unbound candidate")
    if "origin_id" in result and (
        evidence["origin_id"] != result["origin_id"]
        or key(loads((folder / "origin.json").read_bytes())) != result["origin_id"]
        or key(loads((folder / "parameter-challenges.json").read_bytes()))
        != evidence["parameter_challenges_id"]
    ):
        raise ValueError("changed planning or challenge evidence")
    candidate = folder, evidence["grid"], record["tested_settings"]
    for i in range(len(grid)):
        _solid(candidate, i)
    return candidate


def _solid(candidate, index):
    folder, grid, _ = candidate
    case = folder / f"check-{index}"
    if case.is_symlink():
        raise ValueError("unsafe candidate path")
    data = stable_step(edits._step(case / "part.step"))
    if attachment.digest(data) != grid[index]["step_sha256"]:
        raise ValueError("candidate solid changed")
    return data


def _comparison(before, after, a, b):
    report = edits.compare(before, after, {}, competition=True)
    if report.get("status") == "unverified" and "imbalance" in report:
        return overlap.separation(report, before, after, a, b)
    edits._validate(report, edits.policy({}))
    if (
        report["status"] != "pass"
        or report["before_sha256"] != attachment.digest(before)
        or report["after_sha256"] != attachment.digest(after)
        or not math.isclose(
            report["before_mm3"], a["volume_mm3"], rel_tol=1e-7, abs_tol=1e-6
        )
        or not math.isclose(
            report["after_mm3"], b["volume_mm3"], rel_tol=1e-7, abs_tol=1e-6
        )
    ):
        raise ValueError("inconsistent competition measurement")
    change = report["symmetric_difference_mm3"]
    common = report["common_mm3"]
    iou = common / (common + change)
    if not math.isclose(report["iou"], iou, rel_tol=1e-10):
        raise ValueError("inconsistent overlap")
    return {"iou": iou, "symmetric_difference_mm3": change}


def compare(left, right):
    rows = []
    for i, (a, b) in enumerate(zip(left[2], right[2], strict=True)):
        before, after = _solid(left, i), _solid(right, i)
        rows.append(
            {
                "setting_index": i,
                **_comparison(before, after, a, b),
                "similar_moments": bool(
                    np.allclose(signature(a), signature(b), rtol=1e-6, atol=1e-9)
                ),
                "euler_changed": a["boundary_euler"] != b["boundary_euler"],
            }
        )
    if all(r.get("symmetric_difference_mm3", math.inf) <= 1e-6 for r in rows):
        relation = "same_solid"
    elif any(
        r.get("iou", r.get("iou_upper_bound")) >= 0.99 or r["similar_moments"]
        for r in rows
    ):
        relation = "similarity_review"
    else:
        relation = "different_geometry"
    return {"relation": relation, "settings": rows}


def compete(task, root, propose, identity, turns, count, origin):
    allocations = budgets(turns, count)
    frozen = deepcopy(task)
    grid, _ = session.validate(frozen)
    root.mkdir(mode=0o700)
    planning = 2 if origin is not None else 0
    if origin is not None:
        write(root / "origin.json", origin)
    write(root / "task.json", frozen)
    results = []
    accepted = {}
    pairs = []
    report = {
        "schema": "data-gen/competition/1",
        "evaluation_id": key(frozen),
        "status": "incomplete",
        "allocations": allocations,
        "planning_calls": planning,
        "total_call_limit": turns + planning,
        "candidates": results,
        "pairs": pairs,
        "novelty_established": False,
        "manufacturing_qualified": False,
    }
    write(root / "competition.json", report)
    for i, limit in enumerate(allocations):
        folder = root / f"candidate-{i}"
        result = session.run(
            frozen,
            folder,
            propose,
            identity,
            limit,
            origin=origin,
            candidate=(i, count),
        )
        results.append(result)
        write(root / "competition.json", report)
        if result["status"] == "adapter_error":
            # Never start another branch after an uncertain transport error.
            break
        if result["status"] == "passed_checks":
            accepted[i] = folder
    report["passed_candidates"] = len(accepted)
    report["turns"] = planning + sum(r["turns"] for r in results)
    if results[-1]["status"] == "adapter_error":
        report["status"] = "adapter_error"
    elif not accepted:
        report["status"] = "no_passing_candidate"
    else:
        try:
            verified = {
                i: _read(folder, results[i], grid) for i, folder in accepted.items()
            }
            for a, b in combinations(verified, 2):
                pairs.append(
                    {"left": a, "right": b, **compare(verified[a], verified[b])}
                )
            # A deterministic shortlist, not connected components: similarity
            # isn't transitive. Never use the private checks to steer a retry.
            keep = []
            for i in verified:
                if all(
                    r["relation"] == "different_geometry"
                    for r in pairs
                    if r["right"] == i and r["left"] in keep
                ):
                    keep.append(i)
            report.update(status="passed_checks", review_shortlist=keep)
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            ArithmeticError,
            OSError,
            subprocess.SubprocessError,
            np.linalg.LinAlgError,
        ):
            report["status"] = "unverified"
    write(root / "competition.json", report)
    return report
