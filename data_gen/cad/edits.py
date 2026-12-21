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
    }:
        raise ValueError("invalid edit policy")
    windows = data.get("windows", [])
    minimum = data.get("minimum_change_mm3", 0)
    mode = data.get("mode", "either")
    if (
        not isinstance(windows, list)
        or len(windows) > 16
        or mode not in ("either", "add", "remove")
        or type(minimum) not in (int, float)
        or not 0 <= minimum <= 1e12
        or ("windows" in data and not windows)
    ):
        raise ValueError("invalid edit scope")
    return {
        "windows": [resolve(s, {}) for s in windows],
        "mode": mode,
        "minimum_change_mm3": minimum,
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


def _validate(report, rule):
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


def compare(before, after, rule):
    rule = policy(rule)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "before.step").write_bytes(before)
        (work / "after.step").write_bytes(after)
        write(work / "policy.json", rule)
        subprocess.run(
            kernel(work, "cad.difference"),
            env=ENV,
            timeout=30,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        report = loads((work / "result.json").read_bytes())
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
