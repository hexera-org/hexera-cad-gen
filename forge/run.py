"""Campaign driver: write planned alternatives, then execute and score them."""

import argparse
import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from .cases import batch_identity, measurement_key, variants
from .invariants import qualify
from .isolation import ENV, kernel
from .policy import eligibility, experiment, over_budget
from .strict import loads


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False, sort_keys=True) + "\n")


def attempt(case, root, timeout, mesh_size=None, research=False, *, seed=1):
    if type(seed) is not int or not 1 <= seed < 2**31:
        raise ValueError("invalid mesher seed")
    work = root / case["id"]
    work.mkdir()
    # The kernel never receives the mutation label, intended failed check or brief.
    payload = {k: case[k] for k in ("steps", "spec", "values")}
    request = {"case": payload, "mesh_size": mesh_size, "research": research}
    if seed != 1:
        request["seed"] = seed
    write(work / "input.json", request)
    row = {
        k: case[k]
        for k in ("id", "family", "kind", "target", "parent", "child", "contract")
    }
    try:
        with (work / "kernel.log").open("w") as log:
            subprocess.run(
                kernel(work, "worker", "/work"),
                stdin=subprocess.DEVNULL,
                timeout=timeout,
                check=True,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=ENV,
            )
        result = loads((work / "result.json").read_text())
        if (
            not isinstance(result, dict)
            or set(result) & set(row)
            or result.get("status") not in ("pass", "fail", "unverified")
        ):
            raise ValueError("invalid worker result")
        row.update(result)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        row.update(
            status="unverified",
            mesh_outcome="worker_error",
            experiment={**experiment(mesh_size, research), "seed": seed},
        )
        checkpoint = work / "cad.json"
        if checkpoint.exists():
            row.update(loads(checkpoint.read_text()))
        row["error"] = {
            "stage": "worker",
            "reason": str(exc),
            "timeout": isinstance(exc, subprocess.TimeoutExpired),
        }
        row["eligibility"] = eligibility(row)
    return row


def summarize(rows):
    summary = {}
    bound = any("batch" in r for r in rows)
    if bound:
        identity = batch_identity(rows)
        if any(r.get("batch") != identity for r in rows):
            raise ValueError("rows do not match the complete campaign population")
    for family in sorted({r["family"] for r in rows}):
        group = [r for r in rows if r["family"] == family]
        positives = [r for r in group if r["kind"] != "mutant"]
        negatives = [r for r in group if r["kind"] == "mutant"]
        detected = [
            r
            for r in negatives
            if r["status"] == "fail"
            and r.get("crosscheck", {}).get("status") != "disagreement"
            and (
                not r.get("error")
                or r.get("mesh_outcome")
                in ("generation_error", "export_error", "audit_error", "interrupted")
            )
            and r.get("checks", {}).get(r["target"], {}).get("status") == "fail"
        ]
        errors = [r["id"] for r in group if r.get("error")]
        reviews = [
            r["id"]
            for r in group
            if r.get("eligibility") == "review"
            or (
                "eligibility" not in r
                and r.get("mesh")
                and r["mesh"].get("audit", {}).get("status") == "review"
            )
        ]
        collisions = []
        if bound:
            seen = {}
            for row in positives:
                if row["kind"] == "control" or row["status"] != "pass":
                    continue
                signature = measurement_key(row["facts"])
                previous = seen.setdefault(signature, row["id"])
                if previous != row["id"]:
                    collisions.append([previous, row["id"]])
        # A longer tool outside the stock is a useful equivalence check, but
        # cannot be the only positive alternative. Do not count the same fault
        # twice just because two replacement tools have different dimensions.
        novel_control = False
        duplicate_faults = []
        if bound:
            for row in positives:
                if row["kind"] == "control" and row["status"] == "pass":
                    novel_control |= measurement_key(row["facts"]) not in seen
            faults = {}
            for row in negatives:
                facts = row.get("facts", {})
                if facts.get("center_mm") is None:
                    continue
                previous = faults.setdefault(measurement_key(facts), row["id"])
                if previous != row["id"]:
                    duplicate_faults.append([previous, row["id"]])
        summary[family] = {
            "positive_cases": len(positives),
            "positive_pass": sum(r["status"] == "pass" for r in positives),
            "mutants": len(negatives),
            "mutants_passing_structure": sum(
                r.get("structure") == "pass" for r in negatives
            ),
            "target_detected": len(detected),
            "missed_targets": [r["id"] for r in negatives if r not in detected],
            "false_accepts": [r["id"] for r in negatives if r["status"] == "pass"],
            "rejected_positives": [r["id"] for r in positives if r["status"] != "pass"],
            "unverified": sum(r["status"] == "unverified" for r in group),
            "meshed": sum(bool(r.get("mesh")) for r in group),
            "errors": errors,
            "qualified": bool(
                negatives
                and sum(r["kind"] == "nominal" for r in positives) == 1
                and len({r["id"] for r in group}) == len(group)
                and len({r["child"] for r in group}) == len(group)
                and len({(r["parent"], r["contract"]) for r in group}) == 1
                and any(r["kind"] == "control" for r in positives)
                and (not bound or novel_control)
                and not duplicate_faults
                and any(r["kind"] == "probe" for r in positives)
                and len(detected) == len(negatives)
                and not any(
                    r.get("error")
                    and r.get("mesh_outcome") not in ("generation_error", "audit_error")
                    for r in group
                )
                and not any(r.get("eligibility") == "unverified" for r in positives)
                and not reviews
                and not collisions
                and all(r["status"] == "pass" for r in positives)
            ),
        }
        if bound:
            if duplicate_faults:
                summary[family]["indistinguishable_faults"] = duplicate_faults
            if not novel_control and any(r["kind"] == "control" for r in positives):
                summary[family]["no_distinct_control"] = True
            summary[family]["indistinguishable_probes"] = collisions
            if all("mesh_outcome" in r for r in group):
                summary[family]["mesh_outcomes"] = dict(
                    Counter(r["mesh_outcome"] for r in group)
                )
                summary[family]["eligibility"] = dict(
                    Counter(r["eligibility"] for r in group)
                )
            if any("audit" in (r.get("mesh") or {}) for r in group):
                summary[family]["mesh_review"] = reviews
    return {
        "count": len(rows),
        "outcomes": dict(Counter(r["status"] for r in rows)),
        "families": summary,
    }


def campaign(documents, root, workers=1, timeout=30.0, mesh_size=None, research=False):
    if type(research) is not bool or (research and mesh_size is None):
        raise ValueError("research mode requires a mesh size")
    if (
        type(workers) is not int
        or not 1 <= workers <= 16
        or type(timeout) not in (float, int)
        or not 0 < timeout <= 600
    ):
        raise ValueError("expected 1..16 workers and a timeout in (0,600] seconds")
    if mesh_size is not None and (
        type(mesh_size) not in (float, int) or not 0.1 <= mesh_size <= 100
    ):
        raise ValueError("mesh size must be in [0.1,100] mm")
    cases = [c for d in documents for c in variants(d)]
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("empty campaign or duplicate family")
    for doc in documents:
        qualify(doc)
    if mesh_size is not None:
        for case in cases:
            b = case["spec"]["bounds"]
            if over_budget(b, mesh_size):
                raise ValueError("requested mesh exceeds pilot envelope budget")
    root.mkdir(parents=True, exist_ok=False)
    write(
        root / "manifest.json",
        {
            "version": 6,
            "research": research,
            "documents": documents,
            "cases": cases,
            "mesh_size": mesh_size,
            "timeout_s": timeout,
        },
    )
    results = []
    identity = batch_identity(cases)
    run = partial(
        attempt, root=root, timeout=timeout, mesh_size=mesh_size, research=research
    )
    with (root / "rows.jsonl").open("x") as file, ThreadPoolExecutor(workers) as pool:
        for row in pool.map(run, cases):
            row["batch"] = identity
            print(json.dumps(row, allow_nan=False), file=file, flush=True)
            results.append(row)
    summary = summarize(results)
    write(root / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("designs", nargs="+", type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--mesh-mm", type=float)
    parser.add_argument(
        "--research",
        action="store_true",
        help="attempt structurally measurable CAD rejects as experiments only",
    )
    args = parser.parse_args()
    result = campaign(
        [loads(f.read_text()) for f in args.designs],
        args.output,
        args.workers,
        args.timeout,
        args.mesh_mm,
        args.research,
    )
    print(json.dumps(result, indent=2))
    return int(not all(r["qualified"] for r in result["families"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
