"""Session-local comparison of complete programs on a common public contract."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from math import fsum, isfinite

from .. import privacy
from ..cases import measurement_key
from ..run import attempt, write
from ..strict import key
from . import discovery, finishing, milling, shell
from .batch import MAX_CALLS
from .language import FeatureError, lower
from .repair import settings


def selection(case, row):
    """Only compare selection after the underlying trace has been confirmed."""
    faces = None
    if shell.active(case["steps"]):
        faces = [face["kind"] for face in row["trace"][1]["shell"]["outer"]]
    rails = [s["selected_edges"] for s in row["trace"] if s["op"] in finishing.OPS]
    return faces, rails


def consistent(first, current):
    return (
        first[0] == current[0]
        and len(first[1]) == len(current[1])
        and all(
            finishing.same_selection(a, b)
            for a, b in zip(first[1], current[1], strict=True)
        )
    )


def failure(case, row):
    """Give repair coordinates, not entire reports or free-form diagnostics."""
    if row["case_id"] != key({k: v for k, v in case.items() if k != "id"}):
        raise ValueError("mismatched failure")
    checks = privacy.observations(row["checks"])
    failed = [name for name, check in checks.items() if check["status"] == "fail"]
    if not failed:
        return {"status": "unverified"}
    result = {"status": "fail", "failed": failed[:6]}
    for name in failed:
        if name.startswith("region:"):
            gauge = checks[name]
            result["defect"] = {
                "gauge": name,
                **{
                    k: gauge[k]
                    for k in ("expected", "violation_mm3", "largest_centroid_mm")
                    if k in gauge
                },
            }
            break
    if "billet_milling" in failed:
        report = checks["billet_milling"]
        result["sealed_cavities"] = report["sealed_cavities"]
        if "directions" in report:
            result["direction_lower_bound"] = report["directions"]["lower_bound"]
        for name, target in report["targets"].items():
            if target["status"] == "fail":
                result["blocked_target"] = name
                result["obstructions_mm3"] = {
                    side: {
                        k: v["violation_mm3"]
                        for k, v in route["segments"].items()
                        if v["status"] == "fail" and k in ("cutter", "holder")
                    }
                    for side, route in target["routes"].items()
                }
                break
    privacy.check_payload(result)
    return result


def _floor_result(case, row):
    query = case["discover_access"]
    report = discovery.feedback(
        row.get("discovery"),
        query["tools"],
        case["spec"]["bounds"],
        case["steps"],
        query=query,
        facts=row["facts"],
    )
    if report["status"] != "pass":
        result = {"status": report["status"], "failed": ["floor_access"]}
        if query.get("stepped") or query.get("cavity_tree"):
            if "defect" in report:
                result["floor_defect"] = report["defect"]
            return result
        if report.get("stages"):
            result["floor_defect"] = report["stages"][-1]
            return result
        # Report the best measured attempt on one blocked feature, not the
        # first failed tool on a floor that another tool successfully covers.
        for feature in report.get("features", []):
            routes = [r for trial in feature["trials"] for r in trial.values()]
            if any(r["status"] == "pass" for r in routes):
                continue
            measured = [r["coverage"] for r in routes if "coverage" in r]
            if measured:
                best = max(measured, key=lambda c: c["fraction"])
                result["floor_defect"] = {
                    k: best[k]
                    for k in (
                        "fraction",
                        "unreachable_mm2",
                        "center_components",
                        "missed_point_mm",
                        "missed_distance_mm",
                    )
                    if k in best
                }
                break
        if report.get("occluded"):
            result["occluded"] = True
        return result
    if query.get("staged"):
        plan = report["plan"]
        last = (
            report["summary"]
            if query.get("stepped") or query.get("cavity_tree")
            else plan[-1]
        )
        return {
            "status": "pass",
            "floor_residual_mm2": last["residual_mm2"],
            "floor_residual_mm3": last["residual_mm3"],
            "floor_fraction": last["fraction"],
            "floor_entries": len(report["suggested"]["access"]),
            "floor_tools": [s["tool_index"] for s in plan],
            **(
                {
                    "floor_order": [s["level"] for s in plan],
                    "floor_changes": last["tool_changes"],
                    **(
                        {"largest_remnant_mm3": last["largest_remnant_mm3"]}
                        if "maximum_remnant_mm3" in query
                        else {}
                    ),
                    **(
                        {"fine_cut_mm3": last["fine_cut_mm3"]}
                        if "roughing_radius_mm" in query
                        else {}
                    ),
                }
                if query.get("cavity_tree")
                else {}
            ),
        }
    selected = [
        f["trials"][f["tool_index"]][f["side"]]["coverage"]
        for f in report["features"]
        if "floor_area_mm2" in f
    ]
    if not selected or len(selected) != report["floor_count"]:
        raise ValueError("incomplete floor screening")
    return {
        "status": "pass",
        "floor_residual_mm2": fsum(c["unreachable_mm2"] for c in selected),
        "floor_fraction": min(c["fraction"] for c in selected),
        "floor_entries": sum(c["center_components"] for c in selected),
    }


def _measure(job, confirm):
    folder, case = job
    try:
        row = attempt(case, folder, 30, preview=True)
        if row["status"] == "fail":
            return failure(case, row)
        if row["status"] == "pass":
            confirm(case, row, folder)
            facts = row["facts"]
            signature = measurement_key(facts)
            if not all(map(isfinite, signature)) or facts["volume_mm3"] <= 0:
                raise ValueError("invalid measured solid")
            result = {
                "status": "pass",
                "signature": signature,
                "selection": selection(case, row),
                "volume_mm3": facts["volume_mm3"],
                "faces": facts["faces"],
                "operations": len(case["steps"]),
            }
            if case.get("billet_milling", {}).get("access"):
                result["targets"] = row["checks"]["billet_milling"]["targets"]
            if "discover_access" in case:
                coverage = _floor_result(case, row)
                if coverage["status"] != "pass":
                    return coverage
                result.update(coverage)
            return result
    except Exception:  # noqa: BLE001 - isolate kernel failures, never forward diagnostics
        return {"status": "unverified"}
    return {"status": "unverified"}


def _summary(rows):
    for i, row in enumerate(rows):
        if row["status"] != "pass":
            return {**row, "setting": i}
        if i and not consistent(rows[0]["selection"], row["selection"]):
            return {"status": "unverified", "setting": i, "selection_changed": True}
    if len({r["signature"] for r in rows}) != len(rows):
        return {"status": "fail", "indistinguishable_edits": True}
    objectives = {
        "peak_" + name: max(r[name] for r in rows)
        for name in ("volume_mm3", "faces", "operations")
    }
    result = {"status": "pass", "objectives": objectives}
    if "floor_fraction" in rows[0]:
        result["minimum_floor_fraction"] = min(r["floor_fraction"] for r in rows)
        objectives["peak_floor_residual_mm2"] = max(
            r["floor_residual_mm2"] for r in rows
        )
        objectives["peak_floor_entries"] = max(r["floor_entries"] for r in rows)
        if "floor_tools" in rows[0]:
            objectives["peak_floor_residual_mm3"] = max(
                r["floor_residual_mm3"] for r in rows
            )
            objectives["floor_tool_count"] = len(
                {i for r in rows for i in r["floor_tools"]}
            )
            result["floor_tools"] = [r["floor_tools"] for r in rows]
            if "floor_order" in rows[0]:
                result["floor_order"] = [r["floor_order"] for r in rows]
                objectives["peak_tool_changes"] = max(r["floor_changes"] for r in rows)
                if "largest_remnant_mm3" in rows[0]:
                    objectives["peak_remnant_mm3"] = max(
                        r["largest_remnant_mm3"] for r in rows
                    )
                if "fine_cut_mm3" in rows[0]:
                    objectives["peak_fine_cut_mm3"] = max(
                        r["fine_cut_mm3"] for r in rows
                    )
                    objectives["peak_floor_passes"] = max(
                        len(r["floor_tools"]) for r in rows
                    )
    if "targets" in rows[0]:
        # A single set of orientations covering every sampled setting. The
        # contract's hard direction limit is still applied per individual part.
        targets = {
            (i, k): v for i, r in enumerate(rows) for k, v in r["targets"].items()
        }
        sides = milling.cover(targets, {"pass"})
        objectives["shared_direction_count"] = len(sides)
        result["shared_sides"] = sides
    return result


def _dominates(a, b):
    return all(a[k] <= b[k] for k in b) and any(a[k] < b[k] for k in b)


def _frontier(candidates):
    passing = {c["index"]: c["objectives"] for c in candidates if c["status"] == "pass"}
    return [
        i
        for i, vector in passing.items()
        if not any(_dominates(other, vector) for other in passing.values())
    ]


class Portfolio:
    """Owned by one draft only; no provider, task, corpus or private grid."""

    def __init__(self):
        self.saved = {}
        self.cache = {}

    def compare(self, action, previous, public, root, turn, active, contract, confirm):
        programs = action["programs"]
        if not isinstance(programs, list) or not 2 <= len(programs) <= MAX_CALLS:
            raise ValueError("expected 2..4 programs")
        grid = settings(public["parameters"])
        options = deepcopy(
            {k: v for k, v in action.items() if k not in ("tool", "programs")}
        )
        privacy.check_payload(options)
        specs = [contract(options, values, public["bounds"]) for values in grid]
        results, jobs, refs = [], {}, {}
        snapshots = {}
        for index, source in enumerate(programs):
            result = {"index": index}
            results.append(result)
            try:
                program = deepcopy(previous if source == "previous" else source)
                privacy.check_payload(program)
                cases = _cases(program, grid, specs)
            except FeatureError as exc:
                result.update(status="invalid", source_index=exc.index, code=exc.code)
            except (
                ValueError,
                KeyError,
                TypeError,
                ArithmeticError,
                IndexError,
                SyntaxError,
                RecursionError,
                privacy.Halt,
            ):
                result.update(status="invalid")
            else:
                snapshots[index] = program
                folder = root / f"candidate-{index}"
                folder.mkdir(mode=0o700)
                write(folder / "source.json", program)
                refs[index] = []
                for case in cases:
                    digest = key(case)
                    refs[index].append(digest)
                    if digest not in self.cache:
                        jobs.setdefault(digest, (folder, case))
                write(folder / "cases.json", refs[index])

        # Plan each exact lowered case once, before dispatch. Never deduplicate
        # by mass, rounded signatures or program name. Keep failures turn-local.
        with ThreadPoolExecutor(max_workers=MAX_CALLS) as pool:
            measured = dict(
                zip(
                    jobs,
                    pool.map(lambda job: _measure(job, confirm), jobs.values()),
                    strict=True,
                )
            )
        observations = self.cache | measured
        for index, ids in refs.items():
            results[index].update(_summary([observations[d] for d in ids]))
        passing = [r["index"] for r in results if r["status"] == "pass"]
        states = {r["status"] for r in results}
        feedback = {
            "status": "pass"
            if passing
            else "fail"
            if states == {"fail"}
            else "unverified",
            "exploration_turn": turn,
            "settings": grid,
            "candidates": results,
            "frontier": _frontier(results),
            "measurements": len(jobs),
            "reused": sum(map(len, refs.values())) - len(jobs),
        }
        if states == {"invalid"}:
            feedback["invalid_action"] = True
        privacy.check_payload(feedback)
        write(
            root / "measured.json",
            {d: [folder.name, case["id"]] for d, (folder, case) in jobs.items()},
        )
        self.cache.update({d: r for d, r in measured.items() if r["status"] == "pass"})
        if passing:
            self.saved[turn] = (active, {i: snapshots[i] for i in passing}, grid, specs)
        return feedback

    def available(self):
        return [
            {"turn": t, "indices": list(programs)}
            for t, (_, programs, _, _) in self.saved.items()
        ]

    def promote(self, action, root, confirm):
        turn, index = action["turn"], action["index"]
        if type(turn) is not int or type(index) is not int:
            raise ValueError("invalid snapshot")
        parent, programs, grid, specs = self.saved[turn]
        program = deepcopy(programs[index])
        cases = _cases(program, grid, specs)
        with ThreadPoolExecutor(max_workers=len(cases)) as pool:
            rows = list(pool.map(lambda case: _measure((root, case), confirm), cases))
        result = {
            **_summary(rows),
            "settings": grid,
            "exploration_turn": turn,
            "index": index,
        }
        privacy.check_payload(result)
        return parent, program, result


def _cases(program, grid, specs):
    return [
        {
            "id": f"setting-{i}",
            "steps": lower(program, values, require_all=True)[0],
            "values": values,
            **spec,
        }
        for i, (values, spec) in enumerate(zip(grid, specs, strict=True))
    ]
