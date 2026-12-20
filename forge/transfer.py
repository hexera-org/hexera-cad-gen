"""Publish a separate CAD/mesh transfer cohort. No V13 physics assumptions."""

import argparse
import json
import math
import shutil
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from .branch_data import match_step, public
from .cohort_audit import choice_coverage
from .coverage_parts import (
    KINDS,
    LEVELS,
    VOLUME_LIMIT,
    component,
    edges,
    plan,
    population,
    verify_geometry,
)
from .diagnostics import verified_snapshot
from .patch_volume import measure
from .ranking import target
from .recovery import verify_cases
from .replication import ARMS, decision, matched_decision
from .run import write
from .strict import key, loads
from .topology import adjacency
from .transitions import extract, labels


def patches(root, output, workers):
    pop = list(population())
    cases = [c for _, cs in pop for c in cs]
    if key(loads((root / "coverage.json").read_bytes())) != key(plan()):
        raise ValueError("wrong coverage plan")
    panels = verify_cases(root / "placements", cases, LEVELS)
    output.mkdir(parents=True, exist_ok=False)
    write(output / "plan.json", plan())
    by_id = {c["child"]: c for c in cases}

    def trial(job):
        panel, t = job
        c = by_id[panel["child"]]
        verify_geometry(c, t["geometry"])
        if t["stage"] != "measured":
            return None
        folder = root / "placements" / str(panel["size_mm"]) / t["arm"] / c["id"]
        row = loads((folder / "result.json").read_bytes())
        return measure((folder / "part.msh").read_bytes(), row["mesh"]["nodes"], c, t)

    with (
        ThreadPoolExecutor(workers) as pool,
        (output / "panels.jsonl").open("x") as log,
    ):
        results = pool.map(trial, [(p, t) for p in panels for t in p["trials"]])
        for p in panels:
            p["features"] = [next(results) for _ in ARMS]
            print(json.dumps(p, allow_nan=False, sort_keys=True), file=log, flush=True)


def load_panels(folder):
    if key(loads((folder / "plan.json").read_bytes())) != key(plan()):
        raise ValueError("changed transfer protocol")
    panels = list(map(loads, (folder / "panels.jsonl").read_bytes().splitlines()))
    cases = [c for _, cs in population() for c in cs]
    index = {}
    for (c, h), p in zip([(c, h) for h in LEVELS for c in cases], panels, strict=True):
        if (
            any(c[k] != p[k] for k in ("child", "parent", "contract"))
            or c["id"] != p["case"]
            or p["size_mm"] != h
            or decision(p["trials"]) != p["decision"]
        ):
            raise ValueError("mismatched transfer panel")
        for t in p["trials"]:
            verify_geometry(c, t["geometry"])
        index[c["child"], c["contract"], h] = p
    return index


def feature_error(case, panel):
    steps = {s["id"]: s for s in case["steps"] if s["id"] in ("feature", "relief")}
    values = []
    incomplete = False
    for trial, measured in zip(panel["trials"], panel["features"], strict=True):
        if measured is None or "error" in measured:
            incomplete = True
            continue
        if set(measured) != set(steps) or trial["stage"] != "measured":
            raise ValueError("unexpected feature inventory")
        for name, step in steps.items():
            row = measured[name]
            if "error" in row:
                incomplete = True
                continue
            expected, _ = component(step["shape"], step["op"])
            actual = row["signed_mm3"]
            if (
                type(actual) not in (int, float)
                or not math.isfinite(actual)
                or actual * expected <= 0
                or row["expected_mm3"] != expected
                or row["relative_error"] != abs(actual / expected - 1)
                or type(row["triangles"]) is not int
                or row["triangles"] <= 0
                or row["loops"] != (2 if step["shape"][0] == "torus" else 1)
            ):
                raise ValueError("invalid feature observation")
            values.append(row["relative_error"])
    return None if incomplete else max(values)


def collect(root, folder, workers):
    panels = load_panels(folder)
    cases = [c for _, cs in population() for c in cs]
    jobs = {}
    (folder / "archives").mkdir()
    with (
        ThreadPoolExecutor(workers) as pool,
        (folder / "states.jsonl").open("x") as log,
    ):
        for h in LEVELS:
            path = folder / "archives" / f"{h}.zip"
            shutil.copyfile(root / path.name, path)
            with verified_snapshot(path) as (z, rows):
                manifest = loads(z.read("manifest.json"))
                if (
                    key(manifest["cases"]) != key(cases)
                    or manifest["mesh_size"] != h
                    or not manifest["research"]
                ):
                    raise ValueError("wrong archive grid")
                for c, row in zip(cases, rows, strict=True):
                    child = c["child"]
                    panel = panels[child, c["contract"], h]
                    if matched_decision(panels, c, row) != panel["decision"]:
                        raise ValueError("unmatched placement baseline")
                    blob = z.read(c["id"] + "/part.step")
                    digest = match_step(root, c, h, blob, panel)
                    if h == LEVELS[0]:
                        jobs[child] = pool.submit(extract, blob)
                    outcome = labels(row, None, case=c)
                    del outcome["graph"]
                    outcome["replication"] = panel["decision"]
                    state = {
                        "child": child,
                        "size_mm": h,
                        "step_payload_sha256": digest,
                        "mesh_sha256": row.get("mesh_sha256"),
                        "checks": row["checks"],
                        "outcome": outcome,
                        "error": row.get("error"),
                    }
                    print(
                        json.dumps(state, sort_keys=True, allow_nan=False),
                        file=log,
                        flush=True,
                    )
    write(folder / "graphs.json", {name: f.result() for name, f in jobs.items()})


def diagnostic(case, state, panel):
    y = state["outcome"]
    base = panel["trials"][0]
    if (
        state["child"] != case["child"]
        or state["size_mm"] != panel["size_mm"]
        or state["mesh_sha256"] != base["mesh_sha256"]
        or y["replication"] != panel["decision"]
        or y["outcome"] != base["stage"]
        or any(
            y[k] != base[k]
            for k in (
                "cad",
                "eligibility",
                "global",
                "local",
                "containment",
                "elements",
            )
        )
    ):
        raise ValueError("unmatched baseline observation")
    if case["target"]:
        if (
            y["replication"] != "cad_rejected"
            or state["checks"][case["target"]]["status"] != "fail"
        ):
            raise ValueError("missed CAD challenge")
    elif any(t["cad"] != "pass" for t in panel["trials"]) or any(
        v["status"] != "pass" for v in state["checks"].values()
    ):
        raise ValueError("failed CAD control")
    for region, gauge in zip(
        case["spec"]["regions"], y["measurements"]["regions"], strict=True
    ):
        check = state["checks"]["region:" + region["id"]]
        if any(check.get(k) != gauge[k] for k in ("fixture_mm3", "violation_mm3")):
            raise ValueError("misaligned measurements")
    error = feature_error(case, panel)
    screened = (
        target(y)[0]
        if panel["decision"] in ("replicated_screen", "review", "cad_rejected")
        else None
    )
    return {
        **y,
        "screen_target": screened,
        "worst_feature_volume_error": error,
        "feature_target": error <= VOLUME_LIMIT
        if screened and error is not None
        else None,
    }


def derive(folder):
    panels = load_panels(folder)
    graphs = loads((folder / "graphs.json").read_bytes())
    records = list(map(loads, (folder / "states.jsonl").read_bytes().splitlines()))
    pop = list(population())
    grid = [(d, c, h) for h in LEVELS for d, cs in pop for c in cs]
    states = {}
    payloads = {}
    quality = defaultdict(Counter)
    for (doc, c, h), state in zip(grid, records, strict=True):
        child = c["child"]
        panel = panels[child, c["contract"], h]
        if (
            payloads.setdefault(child, state["step_payload_sha256"])
            != state["step_payload_sha256"]
        ):
            raise ValueError("inconsistent STEP payload")
        if h == LEVELS[0]:
            adjacency(graphs[child])
        if not math.isclose(
            graphs[child]["volume_mm3"],
            panel["trials"][0]["geometry"]["volume_mm3"],
            rel_tol=1e-8,
        ):
            raise ValueError("changed graph volume")
        y = diagnostic(c, state, panel)
        states[child, h] = {**y, "graph": graphs[child]}
        label = y["replication"]
        if label == "replicated_screen":
            label = {
                True: "feature_screen",
                False: "feature_review",
                None: "feature_unverified",
            }[y["feature_target"]]
        quality[doc["family"]][label] += 1
    if (
        set(payloads) != set(graphs)
        or len(set(payloads.values())) != len(graphs)
        or len(set(map(key, graphs.values()))) != len(graphs)
    ):
        raise ValueError("missing or repeated geometry")
    rows = []
    holdouts = defaultdict(list)
    actions = Counter()
    shifts = Counter()
    same_volume = 0
    for doc, cs in pop:
        for kind, action, p, c in edges(doc, cs):
            a, b = p["child"], c["child"]
            actions[action] += 1
            unchanged = math.isclose(
                graphs[a]["volume_mm3"], graphs[b]["volume_mm3"], rel_tol=1e-8
            )
            if unchanged != (action != "suppress"):
                raise ValueError("unexpected material change")
            same_volume += int(unchanged and a != b)
            for h in LEVELS:
                x = public(p, c, graphs[a], None, h)
                y = states[b, h]
                holdouts[kind].append(len(rows))
                lineage = {
                    "family": doc["family"],
                    "root": cs[0]["child"],
                    "parent": a,
                    "child": b,
                    "size_mm": h,
                    "feature_group": kind,
                    "action": action,
                    "contract": c["contract"],
                }
                # Diagnose, never train on, a shortcut specific to this intervention grid.
                if action == "translate":
                    dx = abs(
                        x["edits"][0]["replace"]["shape"][1]
                        - x["program"][x["edits"][0]["index"]]["shape"][1]
                    )
                    shifts[
                        "correct" if (dx <= 4) == (y["cad"] == "pass") else "incorrect"
                    ] += 1
                rows.append((x, y, lineage))
    if set(holdouts) != set(KINDS):
        raise ValueError("incomplete holdout coverage")
    report = {
        "version": 14,
        "development_only": True,
        "paid_enabled": False,
        "physics": None,
        "rows": len(rows),
        "geometries": len(graphs),
        "panels": len(states),
        "trials": len(states) * len(ARMS),
        "actions_once_per_edge": dict(actions),
        "equal_volume_nonidentity_edges": same_volume,
        "translation_size_shortcut": dict(shifts),
        "quality_by_family": {f: dict(v) for f, v in quality.items()},
        "replication": dict(Counter(y["replication"] for y in states.values())),
        "fixed_task_choices": choice_coverage(rows),
        "holdout_indices": dict(holdouts),
    }
    return rows, report


def ledgers(folder, *, verify=True):
    rows, report = derive(folder)
    names = [
        "plan.json",
        "states.jsonl",
        "panels.jsonl",
        "graphs.json",
        *(f"archives/{h}.zip" for h in LEVELS),
    ]
    for name, table in zip(
        ("inputs", "outcomes", "lineage"), zip(*rows, strict=True), strict=True
    ):
        body = "".join(
            json.dumps(r, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
            for r in table
        ).encode()
        path = folder / (name + ".jsonl")
        if verify:
            if path.read_bytes() != body:
                raise ValueError("changed transfer ledger")
        else:
            path.write_bytes(body)
        names.append(path.name)
    report["sha256"] = {
        name: sha256((folder / name).read_bytes()).hexdigest() for name in names
    }
    if verify:
        if key(report) != key(loads((folder / "manifest.json").read_bytes())):
            raise ValueError("transfer package mismatch")
    else:
        write(folder / "manifest.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--from-run", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    args = parser.parse_args()
    if args.from_run:
        patches(args.from_run, args.folder, args.workers)
        collect(args.from_run, args.folder, args.workers)
        ledgers(args.folder, verify=False)
    result = ledgers(args.folder)
    print({k: v for k, v in result.items() if k not in ("holdout_indices", "sha256")})
