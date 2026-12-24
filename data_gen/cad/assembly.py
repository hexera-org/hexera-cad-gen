"""Replay-gated static fit and rigid motion of co-registered component families."""

from itertools import combinations, product
from math import comb, prod
from pathlib import Path
from tempfile import TemporaryDirectory

from ..program import identifier, number
from ..run import write
from ..strict import key, loads
from . import (
    attachment,
    competition,
    corpus,
    critic,
    edits,
    fit,
    journal,
    paired,
    recipes,
)
from . import insertion as travel

SCHEMA = "data-gen/assembly/1"
MAX_SETTINGS = 64
MAX_PAIRS = 192


def _grid(axes):
    """Join by shared names, never zip independent session row numbers."""
    merged = {}
    for params in axes:
        for name, axis in params.items():
            if name in merged and (
                key(axis[0]) != key(merged[name][0])
                or set(map(key, axis)) != set(map(key, merged[name]))
            ):
                raise ValueError("incompatible shared parameter")
            merged[name] = [axis[0], *sorted(axis[1:])]
    size = prod(map(len, merged.values()))
    if size > MAX_SETTINGS or size * comb(len(axes), 2) > MAX_PAIRS:
        raise ValueError("assembly grid too large")
    names = sorted(merged)
    return [
        dict(zip(names, values, strict=True))
        for values in product(*(merged[n] for n in names))
    ]


class Component:
    def __init__(self, folder):
        result, history, self.candidate = corpus._verify(folder)
        self.axes = history["source"]["axes"]
        self.index = {key(row["values"]): i for i, row in enumerate(self.candidate[1])}
        self.binding = {
            k: result[k]
            for k in ("design_id", "evaluation_id", "evidence_id", "step_sha256")
        }
        self.binding["reviewed"] = "reviews" in result
        self.binding["review_variants"] = result.get("review_variants", False)

    def solid(self, values):
        local = {name: values[name] for name in self.axes}
        return competition._solid(self.candidate, self.index[key(local)])

    def bounds(self, values):
        local = {name: values[name] for name in self.axes}
        return self.candidate[2][self.index[key(local)]]["bounds"]


def _queries(sections):
    if len(sections) > 3:
        raise ValueError("at most three section centers")
    result = []
    for x, y, z, width in sections:
        if number(width) < 0.01:
            raise ValueError("invalid section width")
        result.append({"focus_mm": [number(v) for v in (x, y, z)], "width_mm": width})
    return result


def _measure(
    parts, grid, minimum, queries, folder, stage, plan, journals, *, baseline=None
):
    rows = []
    for values in grid:
        solids = {name: item.solid(values) for name, item in parts.items()}
        for a, b in combinations(sorted(parts), 2):
            left, right = solids[a], solids[b]
            result = fit.check_bytes(left, right, minimum)
            if (
                result["step_sha256"]
                != [attachment.digest(left), attachment.digest(right)]
                or result["minimum_mm"] != minimum
            ):
                raise ValueError("unbound assembly measurement")
            row = {**result, "values": values, "parts": [a, b]}
            stem = f"{stage}-{len(rows)}"
            offsets = None
            rotations = None
            if plan and plan["part"] in (a, b):
                moving = (a, b).index(plan["part"])
                rotating = "start_deg" in plan
                bounds = parts[plan["part"]].bounds(values) if rotating else None
                path, samples = travel.check(
                    left, right, moving, plan, minimum, result, bounds=bounds
                )
                filename = f"{stem}-path.json"
                (folder / filename).write_bytes(attachment.encode(samples))
                row["path"] = {**path, "evidence": filename}
                row["static_status"] = result["status"]
                if result["status"] == "clear":
                    row["status"] = path["status"]
                # Compare a clear revision at the prior witness pose rather
                # than showing an unrelated image of the installed parts.
                field = "rotation" if rotating else "offset_mm"
                pose = path.get(field)
                if baseline is not None and path["status"] == "clear":
                    previous = baseline[len(rows)]
                    if previous["parts"] != [a, b] or previous["values"] != values:
                        raise ValueError("mismatched pose reference")
                    pose = previous["path"].get(field)
                if pose is not None and rotating:
                    rotations = [None, None]
                    rotations[moving] = pose
                elif pose is not None:
                    offsets = [[0, 0, 0], [0, 0, 0]]
                    offsets[moving] = pose
            for item in journals:
                if {item["shaft"], item["bearing"]} != {a, b}:
                    continue
                engagement = journal.check(left, right, [a, b], item)
                row["journal"] = engagement
                row["static_status"] = result["status"]
                if row["status"] == "clear" and engagement["status"] != "pass":
                    row["status"] = (
                        "engagement_failure"
                        if engagement["status"] == "rejected"
                        else "unverified"
                    )
            if queries:
                report, image = paired.overlay(
                    left, right, queries, offsets=offsets, rotations=rotations
                )
                if report["step_sha256"] != result["step_sha256"] or report[
                    "png_sha256"
                ] != attachment.digest(image):
                    raise ValueError("unbound assembly image")
                filename = f"{stem}.png"
                (folder / filename).write_bytes(image)
                row["sections"] = {"image": filename, **report}
            rows.append(row)
    return rows


def _changes(original, revised, rule):
    if original.binding["evaluation_id"] != revised.binding["evaluation_id"] or any(
        original.binding[k] and not revised.binding[k]
        for k in ("reviewed", "review_variants")
    ):
        raise ValueError("replacement changed the task or dropped visual review")
    changes = []
    for values in _grid([original.axes]):
        before, after = original.solid(values), revised.solid(values)
        result = edits.compare(before, after, rule)
        edits._validate(result, rule)
        if result["before_sha256"] != attachment.digest(before) or result[
            "after_sha256"
        ] != attachment.digest(after):
            raise ValueError("unbound assembly repair")
        changes.append({**result, "values": values})
    return changes


def _status(rows):
    states = {row["status"] for row in rows}
    if states == {"clear"}:
        return "clear"
    if not states or states - {
        "clear",
        "interference",
        "insufficient_clearance",
        "engagement_failure",
    }:
        return "unverified"
    return "rejected"


def _evaluate(parts, grid, minimum, queries, folder, replace, rule, plan, journals):
    audit = {
        "schema": SCHEMA,
        "minimum_mm": minimum,
        "components": {name: item.binding for name, item in parts.items()},
        "settings": len(grid),
        "manufacturing_qualified": False,
    }
    if plan:
        audit["rotation" if "start_deg" in plan else "insertion"] = plan
    if journals:
        audit["installed_journals"] = journals
    before = _measure(parts, grid, minimum, queries, folder, "original", plan, journals)
    audit.update(original=before, status=_status(before))
    if replace is None:
        return audit
    name, path = replace
    if audit["status"] != "rejected" or not any(
        name in r["parts"] and r["status"] != "clear" for r in before
    ):
        raise ValueError("no confirmed fit failure for the selected part")
    replacement = Component(path)
    changes = _changes(parts[name], replacement, rule)
    after = _measure(
        {**parts, name: replacement},
        grid,
        minimum,
        queries,
        folder,
        "revised",
        plan,
        journals,
        baseline=before,
    )
    status = _status(after)
    if any(r["status"] == "unverified" for r in changes):
        status = "unverified"
    elif status == "clear" and any(r["status"] != "pass" for r in changes):
        status = "rejected"
    audit.update(
        replaced=name,
        replacement=replacement.binding,
        scope=rule,
        changes=changes,
        revised=after,
        status=status,
    )
    return audit


def run(
    root,
    components,
    minimum,
    *,
    replace=None,
    scope=None,
    sections=(),
    insertion=None,
    rotation=None,
    journals=None,
    replay=False,
):
    """Operator-only: no component source, private gauges or paths in the receipt."""
    if not 2 <= len(components) <= 4 or number(minimum) < 0:
        raise ValueError("expected 2..4 parts and nonnegative minimum clearance")
    paths = {identifier(name): folder for name, folder in components}
    if len(paths) != len(components):
        raise ValueError("duplicate component")
    if (replace is None) != (scope is None) or (
        replace is not None and replace[0] not in paths
    ):
        raise ValueError("one named replacement and a bounded repair scope required")
    rule = critic.RepairScope(scope).rule if scope is not None else None
    queries = _queries(sections)
    interfaces = journal.contract(paths, journals)
    if rotation is not None and insertion is not None:
        raise ValueError("provide a single motion")
    plan = (
        travel.rotation_contract(paths, rotation)
        if rotation is not None
        else travel.contract(paths, insertion)
    )
    sources = list(paths.values())
    if replace is not None:
        sources.append(replace[1])
    if any(root.resolve().is_relative_to(source.resolve()) for source in sources):
        raise ValueError("keep assembly outputs outside component sessions")
    if replay:
        recipes.private(root)
        saved = loads(critic._artifact(root, "audit.json"))
    elif root.exists() or root.is_symlink():
        raise ValueError("expected a new assembly directory")
    parts = {name: Component(folder) for name, folder in paths.items()}
    grid = _grid([item.axes for item in parts.values()])
    # Leave no accepted receipt on interruption. Replay writes only to scratch.
    with TemporaryDirectory(dir=root.parent) as tmp:
        folder = Path(tmp)
        audit = _evaluate(
            parts, grid, minimum, queries, folder, replace, rule, plan, interfaces
        )
        if replay:
            if key(audit) != key(saved):
                raise ValueError("assembly replay mismatch")
            for path in folder.iterdir():
                if critic._artifact(root, path.name) != path.read_bytes():
                    raise ValueError("changed assembly artifact")
        else:
            write(folder / "audit.json", audit)
            folder.rename(root)
    rows = audit.get("revised", audit["original"])
    return {
        "status": audit["status"],
        "audit_id": key(audit),
        "replayed": replay,
        "settings": len(grid),
        "pairs_checked": len(rows),
        "nonclear_pairs": sum(row["status"] != "clear" for row in rows),
        **({"paths_checked": sum("path" in row for row in rows)} if plan else {}),
        **(
            {"journals_checked": sum("journal" in row for row in rows)}
            if interfaces
            else {}
        ),
        "manufacturing_qualified": False,
    }
