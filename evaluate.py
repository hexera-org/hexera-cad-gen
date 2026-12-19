"""Replay a complete batch; no holdout observations enter the fold estimator."""

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

import numpy as np

from designs import ACTIONS, DESIGNS, SIZES, plan


def audit(rows):
    """Join evidence against the full batch plan (not a list of successes)."""
    expected = {
        (d.family, h, a): plan(d, a, h) for d in DESIGNS for h in SIZES for a in ACTIONS
    }
    groups = defaultdict(dict)
    for row in rows:
        json.dumps(row, allow_nan=False)
        family, h, a = row["family"], row["setup"]["size"], row["action"]["op"]
        item = expected.pop((family, h, a), None)
        if item is None or any(row.get(k) != v for k, v in item.items()):
            raise ValueError("duplicate or unplanned state/action/setup")
        stages = ("geometry", "mesh", "physics")
        status = row["status"]
        if status == "ok":
            if row["error"] is not None:
                raise ValueError("unexpected error on successful row")
        elif status not in [s + "_error" for s in stages] or not row["error"]:
            raise ValueError("invalid failure record")
        else:
            i = stages.index(status.removesuffix("_error"))
            if any(row[s] is None for s in stages[:i]) or any(
                row[s] is not None for s in stages[i + 1 :]
            ):
                raise ValueError("invalid failure stage")
        if status == "ok":
            m, p = row["mesh"], row["physics"]
            if not (
                row["geometry"]["volume_mm3"] > 0
                and m["elements"] > 0
                and m["min_sicn"] > 0
                and math.isclose(p["integrated_volume_mm3"], m["volume_mm3"])
                and p["relative_imbalance"] < 1e-7
                and p["relative_residual"] < 1e-7
                and p["compliance_nmm"] > 0
                and math.isclose(p["compliance_nmm"], 2 * p["energy_nmm"], rel_tol=1e-6)
            ):
                raise ValueError("invalid measured evidence")
        groups[family, h][a] = row
    if expected:
        raise ValueError(
            f"missing {len(expected)} planned rows; check the run manifest"
        )
    return groups


def features(row):
    """Pre-action inputs only. No child geometry, IDs, sibling labels or timings."""
    s, a, h = row["state"], row["action"], row["setup"]["size"]
    return [
        math.log(s[k] / h) for k in ("length", "width", "depth", "radius", "gap")
    ] + [
        int(a["op"] == "shift"),
        int(a["op"] == "suppress"),
        a["dy"] / h,
        int(a["op"] == "suppress") * s["radius"] / h,
    ]


def fit_predict(train, test):
    x = np.array([features(r) for r in train])
    y = np.log([r["mesh"]["elements"] for r in train])
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-10] = 1
    z = (x - center) / scale
    # Fixed L2 penalty; no tuning on held-out designs.
    coef = np.linalg.solve(z.T @ z + np.eye(z.shape[1]), z.T @ (y - y.mean()))
    return {
        a: float(np.exp(y.mean() + ((features(r) - center) / scale) @ coef))
        for a, r in test.items()
    }


def regret(group, action):
    return (
        group[action]["mesh"]["elements"]
        / min(r["mesh"]["elements"] for r in group.values())
        - 1
    )


def evaluate(rows):
    groups = audit(rows)
    usable = {
        k: g for k, g in groups.items() if all(r["status"] == "ok" for r in g.values())
    }
    families = sorted({f for f, _ in usable})
    report = {
        "status_counts": dict(Counter(r["status"] for r in rows)),
        "eligible_groups": len(usable),
        "excluded": [list(k) for k in groups if k not in usable],
        "folds": [],
        "mean_regret": {},
    }
    if len(families) < 2:
        return report
    scores = defaultdict(list)
    for family in families:
        training = [g for (f, _), g in usable.items() if f != family]
        fixed = min(ACTIONS, key=lambda a: mean(regret(g, a) for g in training))
        train = [r for g in training for r in g.values()]
        fold = defaultdict(list)
        for (f, h), g in sorted(usable.items()):
            if f != family:
                continue
            predictions = fit_predict(train, g)
            choice = min(ACTIONS, key=predictions.get)
            costs = {a: regret(g, a) for a in ACTIONS}
            actual = {a: g[a]["mesh"]["elements"] for a in ACTIONS}
            base = g["keep"]["physics"]["compliance_nmm"]
            report["folds"].append(
                {
                    "family": f,
                    "size": h,
                    "fixed": fixed,
                    "ranker": choice,
                    "minimum": min(ACTIONS, key=actual.get),
                    "predicted_elements": predictions,
                    "elements": actual,
                    "min_sicn": {a: r["mesh"]["min_sicn"] for a, r in g.items()},
                    "compliance_delta": {
                        a: r["physics"]["compliance_nmm"] / base - 1
                        for a, r in g.items()
                    },
                }
            )
            for name, val in {
                **costs,
                "train_fixed": costs[fixed],
                "uniform": mean(costs.values()),
                "ridge": costs[choice],
                "oracle": min(costs.values()),
            }.items():
                fold[name].append(val)
        for name, values in fold.items():
            scores[name].append(mean(values))
    report["mean_regret"] = {name: mean(values) for name, values in scores.items()}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rows", type=Path)
    rows = [
        json.loads(line) for line in parser.parse_args().rows.read_text().splitlines()
    ]
    print(json.dumps(evaluate(rows), indent=2, allow_nan=False))
