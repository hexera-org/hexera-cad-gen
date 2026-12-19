"""Development-only shortcut and action-choice audit on matched verified archives."""

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from designs import key

from .diagnostics import analyze, verified_snapshot
from .replication import matched_decision, published_panels
from .strict import loads
from .transitions import pre_edit


def features(x):
    """Deliberately cheap baseline: no child graph, kernel, grading or family ID."""
    program = x["program"].copy()
    for change in x["edits"]:
        program[change["index"]] = change["replace"]
    cuts = [s["shape"] for s in program if s and s["op"] == "cut"]
    size = x["mesher"]["size_mm"]
    round_tools = [s for s in cuts if s[0] in ("x", "y", "z", "frustum", "cylinder")]
    radius = max((s[-1] for s in round_tools), default=0)
    gaps = []
    for want, shape, holes in x["constraints"]["regions"]:
        if want != "void" or holes or shape[0] not in ("x", "y", "z"):
            continue
        axis = "xyz".index(shape[0])
        # Containment of a gauge in the best matching projected round cut.
        gaps.append(
            max(
                (
                    s[-1]
                    - shape[-1]
                    - math.hypot(
                        *(s[j + 1] - shape[j + 1] for j in range(3) if j != axis)
                    )
                    for s in round_tools
                    if s[0] == shape[0]
                ),
                default=-10000,
            )
        )
    return {
        "size": size,
        "largest": radius,
        "gap": min(gaps, default=0),
        "relative_gap": min(gaps, default=0) / size,
        "round_tools": len(round_tools),
        "actions": len(x["edits"]),
        "angled_or_tapered": any(s[0] in ("cylinder", "frustum") for s in round_tools),
    }


def v5_shortcut(f):
    """Post-hoc V5 development rule, not a trained classifier or a blind score."""
    if f["angled_or_tapered"]:
        return True
    if not f["round_tools"]:
        return False
    return f["largest"] < (3.3 if f["size"] == 6 else 2.5)


def stump(train):
    """Choose a single threshold and polarity using only the training folds."""
    best = None
    for name in sorted(train[0]["features"]):
        counts = defaultdict(Counter)
        for row in train:
            counts[row["features"][name]][row["review"]] += 1
        left = Counter()
        right = Counter(r["review"] for r in train)
        for cut in sorted(counts):
            left.update(counts[cut])
            right.subtract(counts[cut])
            for polarity in (False, True):
                choice = (left[not polarity] + right[polarity], name, cut, polarity)
                if best is None or choice < best:
                    best = choice
    _, name, cut, polarity = best
    return lambda f: (f[name] <= cut) == polarity


def score(paths):
    runs = []
    manifests = []
    for path in paths:
        with verified_snapshot(path) as (z, rows):
            manifests.append(loads(z.read("manifest.json")))
            runs.append(rows)
    if len({m["version"] for m in manifests}) != 1:
        raise ValueError("cannot combine different measurement schemas")
    panels = published_panels() if manifests and manifests[0]["version"] >= 6 else None
    audit = analyze(runs)
    buckets = defaultdict(list)
    failures = Counter()
    local = []
    for manifest, run in zip(manifests, runs, strict=True):
        parents = {c["family"]: c for c in manifest["cases"] if c["kind"] == "nominal"}
        specs = {d["family"]: d["spec"] for d in manifest["documents"]}
        for case, row in zip(manifest["cases"], run, strict=True):
            if row["status"] != "pass":
                continue
            family = case["family"]
            x = pre_edit(
                parents[family],
                case,
                None,
                row["experiment"],
                specs[family],
                version=manifest["version"],
            )
            f = features(x)
            record = {
                "family": family,
                "features": f,
                "tie": key(x["edits"]),
                "feasible": row["eligibility"] == "screened"
                and (
                    panels is None
                    or matched_decision(panels, case, row) == "replicated_screen"
                ),
                "elements": (row.get("mesh") or {}).get("elements"),
            }
            buckets[family, f["size"]].append(record)
            if row["mesh_outcome"] == "generation_error":
                failures[family] += 1
            if row["mesh_outcome"] == "measured":
                record["review"] = row["mesh"]["audit"]["local"]["status"] == "review"
                local.append(record)
    families = sorted({r["family"] for r in local})
    if len(families) < 2:
        raise ValueError("need measured cases in multiple families")
    folds = {}
    for family in families:
        predict = stump([r for r in local if r["family"] != family])
        test = [r for r in local if r["family"] == family]
        folds[family] = {
            "n": len(test),
            "correct": sum(predict(r["features"]) == r["review"] for r in test),
            "v5_posthoc_correct": sum(
                v5_shortcut(r["features"]) == r["review"] for r in test
            ),
        }
    mixed = []
    decisions = []
    for (family, size), group in sorted(buckets.items()):
        if len({r["review"] for r in group if "review" in r}) == 2:
            mixed.append(family)
        ok = [r for r in group if r["feasible"]]
        if not ok or len(ok) == len(group):
            continue
        optimum = min(r["elements"] for r in ok)
        item = {
            "family": family,
            "size_mm": size,
            "choices": len(group),
            "feasible": len(ok),
            "minimum_elements": optimum,
        }
        for name in ("largest", "gap"):
            chosen = min(group, key=lambda r: (-r["features"][name], r["tie"]))
            tied = [r for r in group if r["features"][name] == chosen["features"][name]]
            item[name + "_ties"] = len(tied)
            item[name + "_feasible_ties"] = sum(r["feasible"] for r in tied)
            item[name + "_excess_elements"] = (
                chosen["elements"] - optimum if chosen["feasible"] else None
            )
        decisions.append(item)
    return {
        "batch": audit["batch"],
        "attempts": audit["attempts"],
        "approved_generation_errors": dict(failures),
        "mixed_local_bins": dict(Counter(mixed)),
        "local_leave_family_out": folds,
        "decisions": decisions,
        "coverage_gate": {
            "at_least_four_contrast_families": len(set(mixed)) >= 4,
            "at_least_two_approved_failure_families": len(failures) >= 2,
            "at_least_three_families_with_feasible_and_infeasible_actions": len(
                {r["family"] for r in decisions}
            )
            >= 3,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+")
    print(
        json.dumps(
            score(parser.parse_args().archives),
            sort_keys=True,
            allow_nan=False,
            indent=2,
        )
    )
