"""Seeded counterexample search against the three frozen Forge design families."""

import argparse
import random
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
from pathlib import Path

from designs import key

from .cases import variants
from .run import attempt, write
from .strict import loads

BRIEFS = Path(__file__).resolve().parents[1] / "briefs"


def trials(rng):
    """One draw per fault stratum, including physically distinct valid controls.

    Use analytic positions independent of the checker. A miss must never be
    disguised by asking the grader which faults it would like to be tested on.
    """
    u = rng.uniform
    yield (
        "manifold",
        "outlet_leak",
        "topology",
        None,
        ["y", u(21, 27), 12, 10, 14, u(0.15, 1.3)],
    )
    yield (
        "manifold",
        "back_pocket",
        "region:back_wall",
        None,
        ["box", u(3, 34), u(19.1, 23.2), u(3, 9), 8, 6, 6],
    )
    yield (
        "manifold",
        "blind_port",
        "region:branch",
        "branch",
        ["z", 24, 12, u(14.05, 18), 18, 3],
    )
    yield (
        "manifold",
        "branch_tool",
        None,
        "branch",
        ["z", 24, 12, u(8, 10), u(23, 26), 3],
    )
    yield (
        "clevis",
        "unwanted_bore",
        "topology",
        None,
        ["z", u(38, 39), u(2, 4), -1, 22, u(0.15, 0.7)],
    )
    side = rng.choice(["left", "right"])
    y = 0 if side == "left" else 18
    yield (
        "clevis",
        "rail_loss",
        f"region:{side}_bottom",
        None,
        ["box", u(14, 30), y, -1, 6, 6, u(1.5, 3.9)],
    )
    yield (
        "clevis",
        "pin_offset",
        "region:pin",
        "pin",
        ["y", 30 + u(0.08, 0.6), -1, 10, 26, 4],
    )
    yield "clevis", "pin_tool", None, "pin", ["y", 30, -u(0.1, 2), 10, u(27, 31), 4]
    yield (
        "flange",
        "sealed_void",
        "topology",
        None,
        ["z", u(-14, -12), 10, u(0.6, 1.5), u(1, 2), u(0.15, 0.9)],
    )
    yield (
        "flange",
        "cross_drill",
        "topology",
        None,
        ["x", -25, u(-13.5, -11), 3, 50, u(0.15, 0.75)],
    )
    yield (
        "flange",
        "blind_pocket",
        "region:lower_web",
        None,
        ["z", u(-14, -11), -12, u(0.4, 4.3), 8, u(0.4, 2)],
    )
    yield (
        "flange",
        "east_offset",
        "region:east",
        "east",
        ["z", 18 + u(0.08, 0.65), 0, -1, 8, 2.5],
    )
    yield "flange", "bolt_tool", None, "east", ["z", 18, 0, -u(0.1, 2), u(9, 12), 2.5]
    # Bracket the 0.02 mm radial allowance on either side. Stay outside the
    # Boolean kernel's numerical ambiguity band rather than label exact tangency.
    yield (
        "flange",
        "permitted_shift",
        None,
        "east",
        ["z", 18 + u(0.015, 0.0199), 0, -1, 8, 2.5],
    )
    yield (
        "flange",
        "excess_shift",
        "region:east",
        "east",
        ["z", 18 + u(0.0202, 0.023), 0, -1, 8, 2.5],
    )
    yield (
        "clevis",
        "rib_position",
        None,
        "back_rib",
        ["box", 0, u(7, 10), u(3, 8), 6, u(3, 6), u(4, 8)],
    )
    yield (
        "manifold",
        "shallow_relief",
        None,
        "relief",
        ["box", u(5, 20), 0, 5, u(7, 13), u(1, 3), 10],
    )


def challenges(seed):
    rng = random.Random(seed)
    parents = {}
    for name in ("manifold", "clevis", "flange"):
        doc = loads((BRIEFS / (name + ".json")).read_text())
        # Stress edits are alternative designs; score the functional contract.
        variants_for_doc = list(variants(doc))
        functional = next(c["spec"] for c in variants_for_doc if c["kind"] == "control")
        parents[name] = [
            {**c, "spec": functional}
            for c in variants_for_doc
            if c["kind"] in ("nominal", "probe")
        ]
    for family, fault, target, step, shape in trials(rng):
        case = deepcopy(rng.choice(parents[family]))
        parent = case["child"]
        if step is None:
            case["steps"].append({"op": "cut", "id": "challenge", "shape": shape})
        else:
            next(s for s in case["steps"] if s["id"] == step)["shape"] = shape
        case.update(
            id=family + "-" + fault,
            kind="control" if target is None else "mutant",
            target=target,
            parent=parent,
            child=key([parent, case["steps"]]),
        )
        yield case


def discrepancy(row):
    if row.get("error") or row["status"] == "unverified":
        return "inconclusive"
    if row["kind"] == "control":
        return None if row["status"] == "pass" else "rejected_control"
    if row["status"] == "pass":
        return "accepted_fault"
    if row["checks"].get(row["target"], {}).get("status") != "fail":
        return "wrong_diagnosis"
    return None


def search(root, seed=0, workers=4, clean=3, limit=8):
    if not 1 <= workers <= 16 or not 1 <= clean <= limit <= 100:
        raise ValueError("expected 1..16 workers and 1 <= clean <= limit <= 100")
    root.mkdir(parents=True, exist_ok=False)
    report = {
        "start_seed": seed,
        "required_clean": clean,
        "limit": limit,
        "rounds": [],
        "attempts": 0,
        "controls": 0,
        "findings": [],
        "clean_streak": 0,
        "passed": False,
    }
    with ThreadPoolExecutor(workers) as pool:
        for i in range(limit):
            current = seed + i
            directory = root / f"round-{current}"
            directory.mkdir()
            cases = list(challenges(current))
            if not cases or {c["kind"] for c in cases} != {"mutant", "control"}:
                raise ValueError("empty or one-sided challenge round")
            write(directory / "plan.json", cases)
            results = list(
                pool.map(partial(attempt, root=directory, timeout=30), cases)
            )
            write(directory / "results.json", results)
            findings = [
                {"seed": current, "id": r["id"], "reason": reason}
                for r in results
                if (reason := discrepancy(r))
            ]
            report["findings"].extend(findings)
            report["rounds"].append(
                {"seed": current, "count": len(results), "findings": len(findings)}
            )
            report["attempts"] += len(results)
            report["controls"] += sum(r["kind"] == "control" for r in results)
            report["clean_streak"] = 0 if findings else report["clean_streak"] + 1
            done = report["clean_streak"] >= clean
            # A later clean draw must not erase an earlier counterexample.
            report["passed"] = done and not report["findings"]
            write(root / "report.json", report)
            if done:
                break
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--clean", type=int, default=3)
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    result = search(args.output, args.seed, args.workers, args.clean, args.limit)
    print(result)
    raise SystemExit(int(not result["passed"]))
