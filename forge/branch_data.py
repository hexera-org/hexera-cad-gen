"""Package V13 as measured states and directed edits, not duplicated observations."""

import argparse
import json
import math
import shutil
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from . import paired
from .branches import LEVELS, dimensions, forks, population, volume
from .cohort_audit import choice_coverage
from .diagnostics import verified_snapshot
from .harvest import protocol
from .policy import experiment
from .ranking import target
from .recheck import step_payload
from .recovery import verify_cases
from .refinement import classify
from .replication import decision, matched_decision
from .run import write
from .strict import key, loads
from .topology import adjacency
from .transitions import extract, labels, pre_edit

FEATURE_LIMIT = 0.01


def bore_errors(case, outcome):
    """Compare measured radial minima with actual round tools, not clearance gauges."""
    errors = []
    for region, data in zip(
        case["spec"]["regions"], outcome["measurements"]["regions"], strict=True
    ):
        kind = region["shape"][0]
        if region["expect"] != "void" or kind not in ("x", "y", "z"):
            continue
        transverse = [i + 1 for i, axis in enumerate("xyz") if axis != kind]
        (radius,) = [
            s["shape"][-1]
            for s in case["steps"]
            if s["op"] == "cut"
            and s["shape"][0] == kind
            and all(s["shape"][j] == region["shape"][j] for j in transverse)
        ]
        measured = data["minimum_radius_mm"]
        if outcome["outcome"] != "measured":
            return None
        if (
            type(measured) not in (int, float)
            or not 0 <= measured < math.inf
            or data["radial_intrusion_mm"] != max(0.0, region["shape"][-1] - measured)
        ):
            raise ValueError("missing or inconsistent radial measurement")
        errors.append(abs(measured / radius - 1))
    return max(errors, default=None)


def validate_plan(plan, *, generating=False):
    expected = protocol()
    source = expected.pop("source")
    if key({k: v for k, v in plan.items() if k != "source"}) != key(expected):
        raise ValueError("changed design, setup or action plan")
    # Only recorded measurement sources are relevant. Downstream diagnostics
    # may be added later; never accept a missing worker, mesher or solver.
    downstream = {"forge/branch_data.py", "forge/yoke_refine.py"}
    if generating and any(
        plan["source"].get(name) != digest
        for name, digest in source.items()
        if name not in downstream
    ):
        raise ValueError("measurement code changed since generation")


def match_step(root, case, size, blob, panel):
    # The archive and placement campaign have separate STEP header timestamps.
    original = (
        root / "placements" / str(size) / "baseline" / case["id"] / "part.step"
    ).read_bytes()
    if sha256(original).hexdigest() != panel["trials"][0][
        "step_sha256"
    ] or step_payload(blob) != step_payload(original):
        raise ValueError("placement and archive STEP payloads differ")
    return sha256(b"".join(step_payload(blob))).hexdigest()


def collect(root, output, workers):
    plan = loads((root / "plan.json").read_bytes())
    validate_plan(plan, generating=True)
    pop = list(population())
    cases = [c for _, _, group in pop for c in group]
    setups = {doc["family"]: setup for doc, setup, _ in pop}
    panels = verify_cases(root / "placements", cases, LEVELS)
    index = {(p["child"], p["contract"], p["size_mm"]): p for p in panels}
    output.mkdir(parents=True, exist_ok=False)
    write(output / "plan.json", plan)
    (output / "archives").mkdir()
    states, payloads = {}, {}
    with (
        ThreadPoolExecutor(workers) as pool,
        (output / "states.jsonl").open("x") as log,
    ):
        for size in LEVELS:
            archive = output / "archives" / f"{size}.zip"
            shutil.copyfile(root / f"{size}.zip", archive)
            with verified_snapshot(archive) as (bundle, rows):
                manifest = loads(bundle.read("manifest.json"))
                if (
                    key(manifest["cases"]) != plan["population"]
                    or manifest["mesh_size"] != size
                    or not manifest["research"]
                    or manifest["version"] != 6
                ):
                    raise ValueError("wrong measurement archive")
                jobs = []
                for c, row in zip(cases, rows, strict=True):
                    child = c["child"]
                    status = matched_decision(index, c, row)
                    if status == "not_replicated":
                        raise ValueError("unmatched baseline")
                    blob = bundle.read(c["id"] + "/part.step")
                    digest = match_step(
                        root, c, size, blob, index[child, c["contract"], size]
                    )
                    if payloads.setdefault(child, digest) != digest:
                        raise ValueError("changed geometry across resolutions")
                    if size == LEVELS[0]:
                        jobs.append((child, pool.submit(extract, blob)))
                    outcome = labels(row, None, case=c)
                    del outcome["graph"]
                    outcome["replication"] = status
                    state = {
                        "child": child,
                        "size_mm": size,
                        "step_payload_sha256": digest,
                        "step_sha256": row["step_sha256"],
                        "mesh_sha256": row.get("mesh_sha256"),
                        "mesh_volume_mm3": (row.get("mesh") or {}).get("volume_mm3"),
                        "nodes": (row.get("mesh") or {}).get("nodes"),
                        "p01_sicn": (row.get("mesh") or {}).get("p01_sicn"),
                        "facts": row["facts"],
                        "checks": row["checks"],
                        "error": row.get("error"),
                        "outcome": outcome,
                        "panel": index[child, c["contract"], size],
                        "physics": None,
                    }
                    states[child, size] = state
                    if status == "replicated_screen":
                        msh = bundle.read(c["id"] + "/part.msh")
                        state["physics"] = pool.submit(
                            paired.measure, msh, setups[c["family"]], row
                        )
                if size == LEVELS[0]:
                    write(
                        output / "graphs.json", {name: f.result() for name, f in jobs}
                    )
                for c in cases:
                    state = states[c["child"], size]
                    if state["physics"] is not None:
                        state["physics"] = state["physics"].result()
                    print(
                        json.dumps(state, sort_keys=True, allow_nan=False),
                        file=log,
                        flush=True,
                    )
                print(
                    size,
                    Counter(
                        s["outcome"]["replication"]
                        for s in states.values()
                        if s["size_mm"] == size
                    ),
                    flush=True,
                )


def check_state(doc, setup, case, size, state):
    panel = state["panel"]
    if (
        state["child"] != case["child"]
        or state["size_mm"] != size
        or panel["case"] != case["id"]
        or panel["size_mm"] != size
        or any(panel[k] != case[k] for k in ("child", "parent", "contract"))
    ):
        raise ValueError("wrong state or panel identity")
    y = state["outcome"]
    base = panel["trials"][0]
    status = decision(panel["trials"])
    if (
        panel["decision"] != status
        or y["replication"] != status
        or state["mesh_sha256"] != base["mesh_sha256"]
        or not state["step_payload_sha256"]
        or not state["step_sha256"]
        or not base["step_sha256"]
        or y["outcome"] != base["stage"]
        or any(
            y[k] != base[k]
            for k in (
                "cad",
                "global",
                "local",
                "containment",
                "elements",
                "eligibility",
            )
        )
    ):
        raise ValueError("inconsistent panel observation")
    expected = volume(doc["family"], dimensions(doc, case))
    if not math.isclose(state["facts"]["volume_mm3"], expected, rel_tol=1e-8) or any(
        not t["geometry"]
        or not math.isclose(t["geometry"]["volume_mm3"], expected, rel_tol=1e-8)
        for t in panel["trials"]
    ):
        raise ValueError("analytical volume disagreement")
    if case["target"]:
        if (
            status != "cad_rejected"
            or state["checks"][case["target"]]["status"] != "fail"
        ):
            raise ValueError("missed seeded fault")
    elif any(t["cad"] != "pass" for t in panel["trials"]) or any(
        v["status"] != "pass" for v in state["checks"].values()
    ):
        raise ValueError("unresolved CAD control")
    if status in {"cad_rejected", "review", "replicated_screen"}:
        target(y)
    for region, gauge in zip(
        case["spec"]["regions"], y["measurements"]["regions"], strict=True
    ):
        check = state["checks"]["region:" + region["id"]]
        if any(check.get(k) != gauge[k] for k in ("fixture_mm3", "violation_mm3")):
            raise ValueError("misaligned CAD gauge")
    if y["outcome"] == "measured" and not math.isclose(
        abs(state["mesh_volume_mm3"] / state["facts"]["volume_mm3"] - 1),
        y["measurements"]["relative_volume_error"],
        abs_tol=1e-12,
    ):
        raise ValueError("inconsistent mesh volume")
    solution = state["physics"]
    if status != "replicated_screen":
        if solution is not None:
            raise ValueError("physics on ineligible mesh")
        return
    expected_job = {
        "setup": setup,
        "mesh_sha256": state["mesh_sha256"],
        "nodes": state["nodes"],
        "elements": y["elements"],
    }
    if not solution or key(solution["job"]) != key(expected_job):
        raise ValueError("missing or mismatched structural job")
    if solution["status"] == "unverified" and solution.get("error"):
        return
    mesh = {
        "volume_mm3": state["mesh_volume_mm3"],
        "min_sicn": y["min_sicn"],
        "elements": y["elements"],
    }
    if (
        solution["status"] != "consistent_discrete"
        or solution.get("error")
        or paired.assess(solution["results"], mesh, state["facts"])
        != solution["max_relative_difference"]
    ):
        raise ValueError("invalid solution evidence")


def compliance(state, degree):
    result = state["physics"]
    if result and result["status"] == "consistent_discrete":
        return result["results"][degree]["direct"]["compliance_nmm"]
    return None


def comparison(states, parent, child):
    """Keep absolute solver measurements separate from evidence about edit effects."""
    if parent == child:
        return {"status": "identity"}
    pairs = [(states[parent, h], states[child, h]) for h in LEVELS]
    report = {}
    for degree in ("p1", "p2"):
        report[degree] = classify(
            [compliance(a, degree) for a, b in pairs],
            [compliance(b, degree) for a, b in pairs],
        )
    if report["p2"]["delta"] is None:
        return {**report, "status": "not_measured"}
    # Reject even seemingly stable ratios when the edited volume is poorly
    # resolved or a nested-material edit violates the expected physical sign.
    errors = []
    signs = []
    for a, b in pairs:
        exact = b["facts"]["volume_mm3"] - a["facts"]["volume_mm3"]
        if abs(exact) < 1e-8:
            raise ValueError("no volume change for nested edit")
        signs.append(exact)
        errors.append(abs((b["mesh_volume_mm3"] - a["mesh_volume_mm3"]) / exact - 1))
    stable = (
        max(errors) <= FEATURE_LIMIT
        and all((s["bore_error"] or 0) <= FEATURE_LIMIT for pair in pairs for s in pair)
        and all(
            r["status"] == "stable_screen"
            and all(
                delta * change < 0
                for delta, change in zip(r["delta"], signs, strict=True)
            )
            for r in report.values()
        )
    )
    return {
        **report,
        "edit_volume_relative_error": errors,
        "status": "stable_screen" if stable else "ambiguous",
    }


def public(parent, child, graph, setup, size):
    if (
        parent["family"] != child["family"]
        or parent["parent"] != child["parent"]
        or parent["contract"] != child["contract"]
        or key(parent["spec"]) != key(child["spec"])
    ):
        raise ValueError("unmatched edit context")
    # Rebase only the public edit encoder. The measured campaign ancestry is
    # retained in the state panel and the root key in the split ledger.
    start = parent["child"]
    x = pre_edit(
        {**parent, "parent": start},
        {**child, "parent": start},
        graph,
        experiment(size, True),
        parent["spec"],
    )
    if len(x["edits"]) != int(child["child"] != start):
        raise ValueError("expected identity or a single feature edit")
    if setup is not None:
        x["structural_setup"] = setup
    return x


def derive(folder):
    plan = loads((folder / "plan.json").read_bytes())
    validate_plan(plan)
    graphs = loads((folder / "graphs.json").read_bytes())
    records = list(map(loads, (folder / "states.jsonl").read_bytes().splitlines()))
    pop = list(population())
    grid = [
        (doc, setup, c, h) for h in LEVELS for doc, setup, cases in pop for c in cases
    ]
    states, payloads, solves = {}, {}, []
    families = defaultdict(Counter)
    for (doc, setup, c, h), state in zip(grid, records, strict=True):
        check_state(doc, setup, c, h, state)
        state["bore_error"] = bore_errors(c, state["outcome"])
        child = c["child"]
        if (
            payloads.setdefault(child, state["step_payload_sha256"])
            != state["step_payload_sha256"]
        ):
            raise ValueError("STEP changed between resolutions")
        graph = graphs[child]
        if h == LEVELS[0]:
            adjacency(graph)
        if not math.isclose(
            graph["volume_mm3"], state["facts"]["volume_mm3"], rel_tol=1e-8
        ):
            raise ValueError("unmatched child graph")
        states[child, h] = state
        families[c["family"]][state["panel"]["decision"]] += 1
        if compliance(state, "p2") is not None:
            solves.append(state["physics"]["max_relative_difference"])
    if (
        len(states) != len(records)
        or set(graphs) != set(payloads)
        or len(set(payloads.values())) != len(graphs)
        or len({key(g) for g in graphs.values()}) != len(graphs)
    ):
        raise ValueError("incomplete or duplicate geometry")
    rows, effects = [], []
    for doc, setup, cases in pop:
        for p, options in forks(doc, cases):
            for c in options:
                a, b = p["child"], c["child"]
                effect = comparison(states, a, b)
                effects.append({"parent": a, "child": b, **effect})
                for h in LEVELS:
                    state = states[b, h]
                    x = public(p, c, graphs[a], setup, h)
                    y = {**state["outcome"], "graph": graphs[b]}
                    y["screen_target"] = (
                        target(y)[0]
                        if y["replication"]
                        in {"cad_rejected", "replicated_screen", "review"}
                        else None
                    )
                    y["max_bore_radius_relative_error"] = state["bore_error"]
                    y["discrete_compliance_nmm"] = {
                        degree: compliance(state, degree) for degree in ("p1", "p2")
                    }
                    y["paired_p2_relative_change"] = (
                        y["discrete_compliance_nmm"]["p2"]
                        / compliance(states[a, h], "p2")
                        - 1
                        if effect["status"] == "stable_screen"
                        else None
                    )
                    lineage = {
                        "family": doc["family"],
                        "root": cases[0]["child"],
                        "parent": a,
                        "child": b,
                        "size_mm": h,
                        "contract": p["contract"],
                        "effect_status": effect["status"],
                    }
                    rows.append((x, y, lineage))
    if [[e["parent"], e["child"]] for e in effects] != plan["edges"]:
        raise ValueError("incomplete edit population")
    coverage = choice_coverage(rows)
    screened_errors = [
        s["bore_error"]
        for s in records
        if s["bore_error"] is not None and s["panel"]["decision"] == "replicated_screen"
    ]
    nontrivial = [row for row in rows if row[0]["edits"]]
    # A new load or a new mesher request cannot turn a reused child into
    # an independent lineage. Group on the root, not the immediate parent.
    split = defaultdict(list)
    for i, (_, _, g) in enumerate(rows):
        split[g["family"]].append(i)
    report = {
        "development_only": True,
        "physical_validation": False,
        "paid_enabled": False,
        "families": {k: dict(v) for k, v in families.items()},
        "distinct_geometries": len(graphs),
        "distinct_panels": len(states),
        "placement_trials": sum(len(s["panel"]["trials"]) for s in records),
        "replication": dict(Counter(s["panel"]["decision"] for s in records)),
        "cross_solved_meshes": len(solves),
        "screened_bores": {
            "panels": len(screened_errors),
            "over_limit": sum(e > FEATURE_LIMIT for e in screened_errors),
            "relative_limit": FEATURE_LIMIT,
            "min": min(screened_errors, default=None),
            "max": max(screened_errors, default=None),
        },
        "without_identity": choice_coverage(nontrivial),
        "holdout_indices": dict(split),
        "max_relative_difference": max(solves, default=None),
        "inconsistent_or_failed_solves": sum(s["physics"] is not None for s in records)
        - len(solves),
        "directed_edges": len(effects),
        "rows": len(rows),
        "fixed_task_choices": coverage,
        "edit_effects": dict(Counter(e["status"] for e in effects)),
        "follow_on_parents": len(
            {g["parent"] for _, _, g in rows if g["parent"] != g["root"]}
        ),
    }
    return rows, effects, report


def ledgers(folder, *, verify=False):
    rows, effects, report = derive(folder)
    digests = {
        name: sha256((folder / name).read_bytes()).hexdigest()
        for name in ("plan.json", "graphs.json", "states.jsonl")
    }
    for name, table in zip(
        ("inputs", "outcomes", "lineage", "effects"),
        (*zip(*rows, strict=True), effects),
        strict=True,
    ):
        path = folder / (name + ".jsonl")
        body = "".join(
            json.dumps(r, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
            for r in table
        ).encode()
        if verify:
            if path.read_bytes() != body:
                raise ValueError("changed transition ledger: " + name)
        else:
            path.write_bytes(body)
        digests[path.name] = sha256(body).hexdigest()
    for size in LEVELS:
        name = f"archives/{size}.zip"
        digests[name] = sha256((folder / name).read_bytes()).hexdigest()
    manifest = {**report, "sha256": digests}
    if verify:
        if key(loads((folder / "manifest.json").read_bytes())) != key(manifest):
            raise ValueError("changed branch dataset")
    else:
        write(folder / "manifest.json", manifest)
    return report


def replay(folder):
    """Replay bundled campaigns and join their immutable observations back to states."""
    ledgers(folder, verify=True)
    states = iter(map(loads, (folder / "states.jsonl").read_bytes().splitlines()))
    graphs = loads((folder / "graphs.json").read_bytes())
    cases = [c for _, _, group in population() for c in group]
    for size in LEVELS:
        with verified_snapshot(folder / "archives" / f"{size}.zip") as (bundle, rows):
            manifest = loads(bundle.read("manifest.json"))
            if (
                key(manifest["cases"]) != key(cases)
                or manifest["mesh_size"] != size
                or not manifest["research"]
            ):
                raise ValueError("archive does not match branch plan")
            for case, row in zip(cases, rows, strict=True):
                state = next(states)
                blob = bundle.read(case["id"] + "/part.step")
                panel = state["panel"]
                outcome = labels(row, None, case=case)
                del outcome["graph"]
                outcome["replication"] = matched_decision(
                    {(case["child"], case["contract"], size): panel}, case, row
                )
                if (
                    any(
                        key(state[k]) != key(row.get(k))
                        for k in (
                            "step_sha256",
                            "mesh_sha256",
                            "facts",
                            "checks",
                            "error",
                        )
                    )
                    or key(outcome) != key(state["outcome"])
                    or sha256(b"".join(step_payload(blob))).hexdigest()
                    != state["step_payload_sha256"]
                    or (
                        size == LEVELS[0]
                        and key(extract(blob)) != key(graphs[case["child"]])
                    )
                ):
                    raise ValueError("state or graph differs from archive")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--from-harvest", type=Path)
    parser.add_argument("--replay-archives", action="store_true")
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=4)
    args = parser.parse_args()
    if args.from_harvest:
        if args.replay_archives:
            parser.error("replay a completed dataset, not a new harvest")
        collect(args.from_harvest, args.folder, args.workers)
        ledgers(args.folder)
    if args.replay_archives:
        replay(args.folder)
    report = ledgers(args.folder, verify=True)
    report.pop("holdout_indices")
    print(json.dumps(report, indent=2))
