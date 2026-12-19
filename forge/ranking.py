"""Grouped, all-action development benchmark. Holdouts are never blind evidence."""

import argparse
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

import numpy as np

from .decisions import features
from .strict import key, loads

DATA = Path(__file__).resolve().parents[1] / "data"


def read_cohort(root, protocol):
    raw = (root / "manifest.json").read_bytes()
    if sha256(raw).hexdigest() != protocol["manifest_sha256"]:
        raise ValueError("unexpected cohort")
    manifest = loads(raw)
    tables = []
    for name in ("inputs", "outcomes", "lineage"):
        raw = (root / (name + ".jsonl")).read_bytes()
        if sha256(raw).hexdigest() != manifest["sha256"][name]:
            raise ValueError("changed transition ledger")
        rows = list(map(loads, raw.splitlines()))
        if len(rows) != manifest["rows"]:
            raise ValueError("incomplete ledger")
        tables.append(rows)
    return list(zip(*tables, strict=True))


def split(rows, protocol):
    groups = protocol["groups"]
    families = [f for group in groups.values() for f in group]
    if (
        len(groups) < 2
        or len(families) != len(set(families))
        or set(families) != {r["family"] for _, _, r in rows}
    ):
        raise ValueError("expected disjoint and exhaustive parent groups")
    owners = {}
    observations = defaultdict(list)
    parents = {}
    for x, y, r in rows:
        family = r["family"]
        if parents.setdefault(family, (r["parent"], r["contract"])) != (
            r["parent"],
            r["contract"],
        ):
            raise ValueError("mixed parents or contracts")
        for identity in (r["parent"], r["child"], key(x["graph"]), key(y["graph"])):
            if owners.setdefault(identity, family) != family:
                raise ValueError("shared geometry across families")
        observations[r["child"]].append(x["mesher"]["size_mm"])
    if any(sorted(h) != protocol["sizes_mm"] for h in observations.values()):
        raise ValueError("incomplete or duplicated resolution grid")
    for group, held in sorted(groups.items()):
        train, test = [], []
        for row in rows:
            (test if row[2]["family"] in held else train).append(row)
        if not train or not test:
            raise ValueError("empty split")
        yield group, train, test


def target(y):
    if y["cad"] not in ("pass", "fail") or y["outcome"] not in (
        "measured",
        "generation_error",
        "audit_error",
    ):
        raise ValueError("censored or unverified evidence requires a separate analysis")
    measured = y["outcome"] == "measured"
    if "measurements" in y:
        # Keep censored and placement-sensitive samples in the ledger, not
        # in a binary success target. Never silently score a missing panel.
        compatible = {
            "replicated_screen": "screened",
            "cad_rejected": "cad_rejected",
            "review": "review",
        }
        if y.get("replication") not in compatible or compatible[
            y["replication"]
        ] != y.get("eligibility"):
            raise ValueError("unconfirmed replication requires a separate analysis")
        if measured and y.get("containment") not in ("pass", "review", "unverified"):
            raise ValueError("missing reverse containment verdict")
        if not measured and y.get("containment") is not None:
            raise ValueError("invented containment verdict")
        if (
            y.get("containment") == "unverified"
            and y["cad"] == "pass"
            and y["global"] == "pass"
            and y["local"] == "no_witness"
        ):
            raise ValueError("unverified containment is not a negative label")
    if measured:
        if (
            y["global"] not in ("pass", "review")
            or y["local"] not in ("no_witness", "review")
            or type(y["elements"]) is not int
            or y["elements"] <= 0
        ):
            raise ValueError("incomplete mesh label")
    elif y["local"] is not None or y["global"] is not None:
        raise ValueError("invented audit label")
    return (
        y["cad"] == "pass"
        and measured
        and y["global"] == "pass"
        and y["local"] == "no_witness"
        and y.get("containment", "pass") == "pass",
        y["cad"] == "fail",
        y["outcome"] == "generation_error",
        y["outcome"] == "audit_error",
    )


def vector(x, kind):
    """No child facts, hidden fixtures, outcome, file position or lineage fields."""
    h = x["mesher"]["size_mm"]
    if kind == "parent_only":
        action = []
    else:
        f = features(x)
        action = [f[k] for k in sorted(f)]
        if kind == "dsl":
            return action
    graph = x["graph"]
    faces = graph["faces"]
    body = [
        h,
        graph["volume_mm3"] / h**3,
        len(faces),
        sum(face["area_mm2"] for face in faces) / h**2,
    ]
    if kind in ("parent_only", "dsl_incidence", "dsl_both"):
        edges = graph["incidence"]
        body.extend(
            [
                len(edges),
                sum(e["curve"] != "Line" for e in edges),
                sum(e["uses"][0] == e["uses"][1] for e in edges),
                min(e["length_mm"] for e in edges) / h,
            ]
        )
    if kind in ("parent_only", "dsl_proximity", "dsl_both"):
        gaps = [e["distance_mm"] / h for e in graph["proximity"]]
        body.extend([len(gaps), sum(g < 1 for g in gaps), min(gaps, default=0)])
    # Parent-only offsets cannot reorder siblings. Interactions make the same
    # action feature depend on the parent without exposing post-edit geometry.
    return action + body + [a * b for a in action for b in body]


def predict(train, inputs, kind, penalty):
    matrix = np.asarray([vector(x, kind) for x, y, _ in train], dtype=float)
    labels = np.asarray([target(y) for _, y, _ in train], dtype=float)
    center = matrix.mean(axis=0)
    scale = matrix.std(axis=0)
    scale[scale < 1e-10] = 1
    z = (matrix - center) / scale
    offset = labels.mean(axis=0)
    coef = np.linalg.solve(
        z.T @ z + penalty * np.eye(z.shape[1]), z.T @ (labels - offset)
    )
    new = np.asarray([vector(x, kind) for x in inputs], dtype=float)
    scores = offset + ((new - center) / scale) @ coef
    if not np.isfinite(scores).all():
        raise ValueError("nonfinite prediction")
    return scores.round(10)


def rank(inputs, scores, seed):
    if len(inputs) != len(scores) or not len(inputs):
        raise ValueError("incomplete ranking")
    ties = [key([seed, x["edits"]]) for x in inputs]
    if len(ties) != len(set(ties)) or not np.isfinite(scores).all():
        raise ValueError("duplicate action or nonfinite ranking")
    return sorted(range(len(inputs)), key=lambda i: (-scores[i], ties[i]))


def grade(order, labels):
    if sorted(order) != list(range(len(labels))) or not order:
        raise ValueError("not a complete ranking")
    feasible = [i for i, y in enumerate(labels) if target(y)[0]]
    first = next((pos for pos, i in enumerate(order, 1) if i in feasible), None)
    choice = labels[order[0]]
    return {
        "success": first == 1,
        "top3": first is not None and first <= 3,
        "first": first,
        "attempts": first or len(order),
        "cad": choice["cad"],
        "outcome": choice["outcome"],
        "excess_elements": choice["elements"]
        - min(labels[i]["elements"] for i in feasible)
        if first == 1
        else None,
    }


def aggregate(records):
    grouped = defaultdict(list)
    for family, record in records:
        grouped[family].append(record)
    per_parent = {
        f: mean(item["success"] for item in items) for f, items in grouped.items()
    }
    excess = [r["excess_elements"] for _, r in records if r["success"]]
    return {
        "parent_macro_top1": round(mean(per_parent.values()), 6),
        "by_parent": {k: round(v, 6) for k, v in per_parent.items()},
        "top1": len(excess),
        "top3": sum(r["top3"] for _, r in records),
        "attempts_until_success_or_exhaustion": sum(r["attempts"] for _, r in records),
        "selected_cad_failures": sum(r["cad"] == "fail" for _, r in records),
        "selected_mesh_outcomes": dict(Counter(r["outcome"] for _, r in records)),
        "median_excess_if_screened": median(excess) if excess else None,
    }


def evaluate(rows, protocol):
    policies = [*protocol["baselines"], *protocol["features"]]
    records = defaultdict(list)
    errors = defaultdict(list)
    decisions = []
    for fold, train, test in split(rows, protocol):
        # Order by a pre-edit digest, independent of case names or outcomes.
        train.sort(key=lambda row: key(row[0]))
        test.sort(key=lambda row: key(row[0]))
        inputs = [x for x, _, _ in test]
        scores = {
            "constant": [0.0] * len(test),
            "keep": [int(not x["edits"]) for x in inputs],
        }
        for name in ("largest", "gap"):
            scores[name] = [features(x)[name] for x in inputs]
        estimates = {
            name: predict(train, inputs, name, protocol["ridge_penalty"])
            for name in protocol["features"]
        }
        for name, values in estimates.items():
            scores[name] = values[:, 0]
        # Only the grader sees held outcomes. Infeasible groups still count.
        truth = np.asarray([target(y) for _, y, _ in test], dtype=float)
        for name, values in estimates.items():
            errors[name].extend((values.clip(0, 1) - truth) ** 2)
        buckets = defaultdict(list)
        for i, (x, _, r) in enumerate(test):
            buckets[r["family"], x["mesher"]["size_mm"]].append(i)
        for (family, h), indices in sorted(buckets.items()):
            candidates = [inputs[i] for i in indices]
            labels = [test[i][1] for i in indices]
            if sum(not x["edits"] for x in candidates) != 1:
                raise ValueError("need exactly one nominal action")
            item = {
                "fold": fold,
                "family": family,
                "size_mm": h,
                "actions": len(indices),
                "screened": sum(target(y)[0] for y in labels),
                "policies": {},
            }
            for name in policies:
                values = [float(scores[name][i]) for i in indices]
                order = rank(candidates, values, protocol["tie_seed"])
                result = grade(order, labels)
                result["choice"] = key(candidates[order[0]]["edits"])
                result["top_ties"] = values.count(max(values))
                item["policies"][name] = result
                records[name].append((family, result))
            decisions.append(item)
    summary = {k: aggregate(v) for k, v in records.items()}
    for name, values in errors.items():
        summary[name]["brier"] = dict(
            zip(
                ("screened", "cad_fail", "generation_error", "audit_error"),
                np.mean(values, axis=0).round(6).tolist(),
                strict=True,
            )
        )
    baseline = max(
        summary[k]["parent_macro_top1"]
        for k in (*protocol["baselines"], "dsl", "parent_only")
    )
    gain = round(summary["dsl_both"]["parent_macro_top1"] - baseline, 6)
    oracle = defaultdict(list)
    for d in decisions:
        oracle[d["family"]].append(d["screened"] > 0)
    ceiling = mean(mean(v) for v in oracle.values())
    headroom = round(ceiling - baseline, 6)
    return {
        "development_only": True,
        "paid_enabled": False,
        "protocol": key(protocol),
        "attempts": len(rows),
        "decisions": decisions,
        "groups": len(decisions),
        "oracle_top1": sum(d["screened"] > 0 for d in decisions),
        "oracle_parent_macro_top1": round(ceiling, 6),
        "maximum_possible_gain": headroom,
        "margin_reachable": headroom >= protocol["minimum_gain"],
        "summary": summary,
        "combined_gain": gain,
        "clears_feasibility_margin": gain >= protocol["minimum_gain"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transitions", type=Path)
    args = parser.parse_args()
    protocol = loads((DATA / "protocol-v7.json").read_bytes())
    print(
        json.dumps(
            evaluate(read_cohort(args.transitions, protocol), protocol),
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
    )
