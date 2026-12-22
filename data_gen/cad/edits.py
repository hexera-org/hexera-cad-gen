"""Bounded edit-locality contracts over independently verified STEP files."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import resolve
from ..recheck import stable_step
from ..run import write
from ..strict import key, loads
from . import attachment


def policy(data):
    if not isinstance(data, dict) or data.keys() - {
        "windows",
        "mode",
        "minimum_change_mm3",
        "proof",
    }:
        raise ValueError("invalid edit policy")
    windows = data.get("windows", [])
    minimum = data.get("minimum_change_mm3", 0)
    proof = data.get("proof", "volume")
    mode = data.get("mode", "either")
    if (
        not isinstance(windows, list)
        or len(windows) > 16
        or mode not in ("either", "add", "remove")
        or type(minimum) not in (int, float)
        or not 0 <= minimum <= 1e12
        or ("windows" in data and not windows)
        or proof not in ("volume", "locality")
        or (proof == "locality" and (not windows or mode != "either"))
    ):
        raise ValueError("invalid edit scope")
    return {
        "windows": [resolve(s, {}) for s in windows],
        "mode": mode,
        "minimum_change_mm3": minimum,
        **({"proof": proof} if proof == "locality" else {}),
    }


def contracts(scopes, axes):
    if not isinstance(scopes, dict) or not scopes or scopes.keys() - axes.keys():
        raise ValueError("invalid edit axes")
    result = {}
    for name, item in scopes.items():
        rule = policy(item)
        if not rule["windows"] or len(axes[name]) < 2:
            raise ValueError("edit scope requires windows and a varying parameter")
        result[name] = rule
    return result


def _step(path):
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size <= attachment.LIMIT
    ):
        raise ValueError("invalid STEP input")
    return path.read_bytes()


def locality_status(report, rule):
    """Certify unchanged exterior and a conservative minimum change, not IoU."""
    if (
        report.get("proof") != "locality"
        or not rule["windows"]
        or rule["mode"] != "either"
    ):
        raise ValueError("invalid locality contract")
    exterior = report["exterior"]
    _validate_volume(exterior, policy({}))
    if (
        type(report["outside_mm3"]) not in (int, float)
        or report["outside_mm3"] != exterior["symmetric_difference_mm3"]
    ):
        raise ValueError("invalid exterior difference")
    for side in ("before", "after"):
        part = report[side]
        for name in ("whole", "inside", "outside"):
            row = part[name]
            if (
                not isinstance(row, list)
                or len(row) != 4
                or not all(type(v) in (float, int) and math.isfinite(v) for v in row)
                or row[0] < 0
            ):
                raise ValueError("invalid partition moments")
        if (
            part["outside"][0] != exterior[side + "_mm3"]
            or part["outside"][0] <= 0
            or part["whole"][0] <= 0
        ):
            raise ValueError("incorrect exterior binding")
        for total, inside, outside in zip(
            part["whole"], part["inside"], part["outside"], strict=True
        ):
            if not math.isclose(total, inside + outside, rel_tol=1e-8, abs_tol=1e-7):
                raise ValueError("unbalanced partition")
    a, b = report["before"], report["after"]
    # |volume(A)-volume(B)| <= volume(A symmetric difference B).
    # Use the weaker of the two measurements, less both numerical guards.
    lower = max(
        0.0,
        min(
            abs(a[k][0] - b[k][0]) - sum(max(1e-7, 1e-8 * p[k][0]) for p in (a, b))
            for k in ("inside", "whole")
        ),
    )
    if exterior["status"] != "pass":
        return "unverified", lower
    if report["outside_mm3"]:
        return "fail", lower
    if any(
        not math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-8)
        for x, y in zip(a["outside"], b["outside"], strict=True)
    ):
        return "unverified", lower
    return ("pass" if lower >= rule["minimum_change_mm3"] else "unverified"), lower


def _validate(report, rule):
    if rule.get("proof") == "locality":
        if (
            not isinstance(report, dict)
            or type(report["change_lower_bound_mm3"]) not in (int, float)
            or (
                report["status"],
                report["change_lower_bound_mm3"],
            )
            != locality_status(report, rule)
        ):
            raise ValueError("invalid locality evidence")
    else:
        _validate_volume(report, rule)


def _validate_volume(report, rule):
    if not isinstance(report, dict) or report.get("status") not in (
        "pass",
        "fail",
        "unverified",
    ):
        raise ValueError("invalid comparison")

    def amount(obj, k):
        value = obj[k]
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("invalid volume evidence")
        return value

    shared = amount(report, "common_mm3")
    outside = 0
    for field, total in (("added", "after_mm3"), ("removed", "before_mm3")):
        diff = report[field]
        volume = amount(diff, "volume_mm3")
        if not math.isclose(
            shared + volume, amount(report, total), rel_tol=1e-8, abs_tol=1e-7
        ):
            raise ValueError("invalid volume balance")
        if rule["windows"]:
            outside += amount(diff, "outside_mm3")
    added, removed = (report[f]["volume_mm3"] for f in ("added", "removed"))
    change = added + removed
    if (
        amount(report, "symmetric_difference_mm3") != change
        or (rule["windows"] and outside != amount(report, "outside_mm3"))
        or (
            report["status"] == "pass"
            and (
                outside
                or change < rule["minimum_change_mm3"]
                or (rule["mode"] == "remove" and added)
                or (rule["mode"] == "add" and removed)
            )
        )
    ):
        raise ValueError("inconsistent comparison")


def compare(before, after, rule, *, competition=False):
    if competition and rule != {}:
        raise ValueError("no comparison bounds on edit contracts")
    rule = policy(rule)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "before.step").write_bytes(before)
        (work / "after.step").write_bytes(after)
        write(work / "policy.json", rule)
        subprocess.run(
            kernel(work, "cad.difference", *(["--competition"] if competition else [])),
            env=ENV,
            timeout=30,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        report = loads((work / "result.json").read_bytes())
    if competition and report.get("status") == "unverified" and "imbalance" in report:
        return report
    try:
        _validate(report, rule)
    except (KeyError, TypeError, ArithmeticError) as exc:
        raise ValueError("incomplete comparison evidence") from exc
    return {
        **report,
        "before_sha256": attachment.digest(before),
        "after_sha256": attachment.digest(after),
    }


def compare_files(before, after, rule):
    return compare(_step(before), _step(after), rule)


def check_grid(scopes, manifest, root):
    """Change one axis at a time while holding all other assignments fixed."""
    index = {key(row["values"]): i for i, row in enumerate(manifest)}
    nominal = manifest[0]["values"]
    results = []

    def read(i):
        step = stable_step(_step(root / f"check-{i}" / "part.step"))
        if attachment.digest(step) != manifest[i]["step_sha256"]:
            raise ValueError("edit evidence changed")
        return step

    for i, row in enumerate(manifest):
        for name, rule in sorted(scopes.items()):
            if row["values"][name] == nominal[name]:
                continue
            base = index[key({**row["values"], name: nominal[name]})]
            result = compare(read(base), read(i), rule)
            _validate(result, rule)
            results.append({"axis": name, "from_case": base, "to_case": i, **result})
            if result["status"] != "pass":
                return results
    return results
