"""CAD-only path of the original disposable construction worker."""

import json
from pathlib import Path

import gmsh

from .cad.quality import reference_overlap, thin_web
from .cad.slices import sections
from .crosscheck import compare, gauge_conflicts
from .inspect import geometry_checks, import_step, inspect_step, shape_facts, verdict
from .program import build
from .strict import loads


def face_page(query):
    """Measure trimmed STEP surfaces; never expose transient OCC tags."""
    matches = []
    model = gmsh.model
    for face in model.getEntities(2):
        kind = model.getType(*face)
        if query.get("kind", kind) != kind:
            continue
        center = model.occ.getCenterOfMass(*face)
        if (
            "near" in query
            and sum((a - b) ** 2 for a, b in zip(center, query["near"], strict=True))
            > query["within"] ** 2
        ):
            continue
        area = model.occ.getMass(*face)
        bounds = model.getBoundingBox(*face)
        matches.append((kind, tuple(center), area, tuple(bounds)))
    start = query.get("offset", 0)
    groups = {}
    for kind, center, area, bounds in sorted(matches)[start : start + 12]:
        groups.setdefault(kind, []).append(
            {"centroid_mm": center, "area_mm2": area, "occ_bounds_mm": bounds}
        )
    return {"total": len(matches), "offset": start, "by_surface": groups}


def measure(case, directory):
    path = directory / "part.step"
    trace = []
    gmsh.clear()
    gmsh.model.add("candidate")
    build(case["steps"], trace)
    before = shape_facts()
    gmsh.write(str(path))
    # Only the exploratory tool can omit gauges. Acceptance always uses inspect_step.
    if case.get("preview") is True and not case["spec"]["regions"]:
        facts = import_step(path)
        structure, basic = geometry_checks(facts, case["spec"]["bounds"], {}, before)
        result = {"facts": facts, "checks": basic, "structure": structure}
    else:
        result = inspect_step(
            path,
            case["spec"],
            case["values"],
            before,
            localize=case.get("preview") is True,
        )
    checks = result["checks"]
    if result["structure"] == "pass" and case["spec"]["regions"]:
        checks.update(gauge_conflicts(case, checks))
    import_step(path)
    if case.get("preview") and "faces" in case:
        result["face_page"] = face_page(case["faces"])
    comparison = compare(result["facts"]["bounds"], case["steps"])
    ineffective = [s["id"] for s in trace if not s["effective"]]
    checks["effective_steps"] = {
        "status": "fail" if ineffective else "pass",
        "ineffective": ineffective,
    }
    if (
        verdict(checks) == "pass"
        or (case.get("preview") and result["structure"] == "pass")
    ) and (fault := thin_web()):
        checks["thin_planar_web"] = fault
    status = verdict(checks)
    if comparison["status"] == "disagreement" or (
        (status == "pass" or case.get("preview"))
        and comparison["status"] != "consistent"
    ):
        status = "unverified"
    overlap = {}
    if status == "pass" and "reference_steps" in case:
        overlap["reference_overlap"] = reference_overlap(case["reference_steps"])
    if case.get("preview") and "sections" in case:
        try:
            result["sections"] = sections(case, result["facts"]["bounds"])
        except Exception:  # noqa: BLE001 - optional inspection cannot certify a shape
            result["sections"] = {}
    return {
        **overlap,
        **result,
        "before": before,
        "status": status,
        "trace": trace,
        "crosscheck": comparison,
    }


if __name__ == "__main__":
    root = Path("/work")
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        row = measure(loads((root / "case.json").read_bytes()), root)
        (root / "report.json").write_text(json.dumps(row, allow_nan=False))
    finally:
        gmsh.finalize()
