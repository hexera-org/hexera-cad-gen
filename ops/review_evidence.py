"""Post-investigation coverage and revision-specific tool evidence."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, slices
from data_gen.strict import key

from . import assembly_vision as av
from . import inspection_tools, investigation
from .production_metadata import write
from .strength_study import read
from .vehicle_checks import require


def sweep_specs(ctx, nominal):
    _, _, d, _ = ctx
    gap = inspection_tools.observations(nominal)["measure"]["lug"]["tip_gap_mm"]
    require(0.1 < gap < 1, "unresolved floor separation")
    # Sample three planes through the straight tip of a lug. Resolve at
    # least 64 source pixels across the gap, without changing legacy views.
    width = min(2 * d["lug_radius"], 5 * gap)
    side = next(n for n in (192, 384, 560) if gap * n / width >= 64)
    axis = d["pcd"] / 2 - d["lug_inset"]
    return [
        {
            "axis": "y",
            "focus": [axis, j * d["lug_radius"] * 0.5, -d["lug_height"] - gap / 2],
            "width": width,
            "keys": ["hub", "plate"],
            "side": side,
        }
        for j in (-1, 0, 1)
    ]


def section_sweep(ctx, nominal):
    folder, source, _, _ = ctx
    req = {**source, "sweep": sweep_specs(ctx, nominal)}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(
            critic._artifact(folder, "assembly.step", 32 * 1024**2)
        )
        report = av.scene(work, req)
        for i, row in enumerate(report["samples"]):
            n = row["spec"]["side"]
            rgb = np.fromfile(work / f"slice-{i}.rgb", dtype=np.uint8).reshape(n, n, 3)
            png = slices.png(rgb)
            stem = f"sweep-{i}.png"
            (folder / stem).write_bytes(png)
            row.update(
                path=stem,
                sha256=attachment.digest(png),
                pitch_mm=row["spec"]["width"] / n,
            )
    return report


def dispatch(ctx, nominal, feature, action):
    """Finite read-only requests; no implicit acceptance of model-provided paths."""
    folder, source, _, _ = ctx
    require(
        source["sha256"] == nominal["process"]["request"]["sha256"], "mixed revision"
    )
    request = {"feature": feature, "tool": action, "step_sha256": source["sha256"]}
    if (feature, action) == ("lug", "sweep"):
        result = section_sweep(ctx, nominal)
    elif (feature, action) == ("lug", "access"):
        result = {
            "mill": nominal["process"]["mill"],
            "passes": read(folder, "machining.json")["features"],
        }
    elif (feature, action) in (
        ("shaft", "first_contact"),
        ("keeper", "removal"),
        ("shaft", "compare"),
    ):
        meta = read(folder / "Concept", "candidate.step.json")
        evidence = read(folder, "counterexamples.json")
        require(
            meta["source_sha256"] == source["sha256"]
            and evidence["revision_id"] == key(meta),
            "wrong comparison",
        )
        before, after = evidence["records"]
        request["compared_to"] = meta["sha256"]
        if action == "first_contact":
            result = evidence["assessment"]["first_interference_brackets_deg"]
        elif action == "removal":
            result = {
                "before": before["rod_alone"],
                "after": after["withdrawal"],
                "clip": evidence["assessment"]["clip"],
                "rod": after["unclipped_rod"],
            }
        else:
            changed = {"pin", "keeper", "clip"}
            sig = meta["reinspection_request"]["signatures"]
            protected = set(source["signatures"]) - changed
            result = {
                "protected": len(protected),
                "signature_regressions": sorted(
                    name
                    for name in protected
                    if source["signatures"][name] != sig.get(name)
                ),
                "new_pairs_checked": len(meta["reinspection"]["modified_pairs"]),
                "assessment": meta["assessment"],
                "nominal_input_improved": evidence["assessment"][
                    "nominal_input_improved"
                ],
            }
    else:
        raise ValueError("unsupported challenge action")
    return {"request": request, "result": result, "id": key([request, result])}


def actions(inquiry, index):
    # Independent controller, not model credit. Order by the first evidence
    # requested, then retain all mandatory challenges regardless of confidence.
    jobs = {
        "geometry": [("shaft", "compare"), ("shaft", "first_contact")],
        "manufacturing": [("lug", "access"), ("lug", "sweep")],
        "assembly": [("keeper", "removal")],
    }
    for role, tasks in jobs.items():
        if role in inquiry["roles"] and inquiry["roles"][role][index]["history"][0][
            "request"
        ]["tool"] in ("motion", "section", "local_gap"):
            tasks.reverse()
    return jobs


def metrics(inquiry):
    # A quantitative request is a useful first action on an already sectioned
    # interface. Track raw model choices separately from controller backstops.
    sessions = [s for rows in inquiry["roles"].values() for s in rows]
    decisions = [d for s in sessions for d in s["decisions"]]
    return {
        "sessions": len(sessions),
        "decisions": len(decisions),
        "fallbacks": sum(d["fallback"] for d in decisions),
        "first_model_quantitative": sum(
            bool(s["decisions"])
            and not s["decisions"][0]["fallback"]
            and s["decisions"][0]["selected"] in ("measure", "motion")
            for s in sessions
        ),
        "controller_forced": sum(
            c["origin"] == "mandatory" for s in sessions for c in s["history"]
        ),
        "abstaining_sessions": sum(s["uncertain"] for s in sessions),
    }


def run(package, checks, visual, inquiry, *, verify=False):
    result = {
        "release": "HOLD",
        "origin": "mandatory controller, not model choices",
        "selection": metrics(inquiry),
        "cases": {},
    }
    saved = read(package, "challenges.json") if verify else None
    for index, (f, label) in enumerate(av.FAMILIES.items()):
        nominal = checks["cases"][f + "-nominal"]["corners"]["nominal"]
        ctx = investigation.context(package, label, visual["cases"][f], nominal)
        rows = {}
        for role, jobs in actions(inquiry, index).items():
            rows[role] = []
            for feature, action in jobs:
                if verify and action == "sweep":
                    recorded = saved["cases"][f][role][len(rows[role])]
                    req = {
                        "feature": feature,
                        "tool": action,
                        "step_sha256": ctx[1]["sha256"],
                    }
                    report = recorded["result"]
                    specs = sweep_specs(ctx, nominal)
                    require(
                        key({**ctx[1], "sweep": specs}) == report["request_id"],
                        "stale sweep",
                    )
                    for j, (spec, view) in enumerate(
                        zip(specs, report["samples"], strict=True)
                    ):
                        require(
                            view["spec"] == spec
                            and view["path"] == f"sweep-{j}.png"
                            and attachment.digest(
                                critic._artifact(ctx[0], view["path"])
                            )
                            == view["sha256"],
                            "changed sweep panel",
                        )
                    row = {"request": req, "result": report, "id": key([req, report])}
                else:
                    row = dispatch(ctx, nominal, feature, action)
                rows[role].append(row)
        result["cases"][f] = rows
    if verify:
        require(saved == result, "changed challenge evidence")
    else:
        write(package / "challenges.json", result)
    return result
