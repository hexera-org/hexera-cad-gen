"""CAD-only path of the original disposable construction worker."""

import json
from hashlib import sha256
from pathlib import Path

import gmsh

from . import bezier, loft, sweep
from .cad import (
    bores,
    brep,
    cubics,
    discovery,
    finishing,
    milling,
    radii,
    routes,
    shell,
    stations,
    thickness,
    walls,
)
from .cad.slices import sections
from .crosscheck import compare, gauge_conflicts
from .inspect import geometry_checks, import_step, inspect_step, shape_facts, verdict
from .program import build
from .recheck import stable_step
from .strict import key, loads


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
        attributes = finishing.face_properties(face, query)
        if attributes is None:
            continue
        area = model.occ.getMass(*face)
        bounds = model.getBoundingBox(*face)
        matches.append((kind, tuple(center), area, tuple(bounds), face, attributes))
    start = query.get("offset", 0)
    groups = {}
    for kind, center, area, bounds, face, attributes in sorted(matches)[
        start : start + 12
    ]:
        measured = {
            "centroid_mm": center,
            "area_mm2": area,
            "occ_bounds_mm": bounds,
            **attributes,
        }
        if kind == "Cylinder":
            measured.update(bores.cylinder(face))
        if kind == "Torus":
            measured.update(routes.torus(face))
        groups.setdefault(kind, []).append(measured)
    return {"total": len(matches), "offset": start, "by_surface": groups}


def measure(case, directory):
    path = directory / "part.step"
    trace = []
    gmsh.clear()
    gmsh.model.add("candidate")
    try:
        build(case["steps"], trace, export_prefixes=path)
    except shell.ShellError as exc:
        return {
            "status": "unverified",
            "shell_error": {"operation_index": len(trace), str(exc): True},
            "trace": trace,
        }
    except bezier.BezierError as exc:
        return {
            "status": "unverified",
            "bezier_error": {"operation_index": len(trace), str(exc): True},
            "trace": trace,
        }
    except loft.LoftError as exc:
        return {
            "status": "unverified",
            "loft_error": {"operation_index": len(trace), str(exc): True},
            "trace": trace,
        }
    except sweep.SweepError as exc:
        return {
            "status": "unverified",
            "sweep_error": {"operation_index": len(trace), str(exc): True},
            "trace": trace,
        }
    except finishing.FinishError as exc:
        return {
            "status": "unverified",
            "finish_error": {"operation_index": len(trace), **exc.details},
            "trace": trace,
        }
    tools = finishing.tools(trace)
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
        checks.update(gauge_conflicts({**case, "steps": tools}, checks))
    import_step(path)
    if shell.active(case["steps"]):
        try:
            check = shell.verify(path, case["steps"], trace)
            shell.validate(path, case["steps"], trace, check, result["facts"])
            checks["shell_geometry"] = check
            checks["shell_minimum"] = {
                "status": "pass"
                if min(check["thicknesses_mm"])
                >= case.get("minimum_web_mm", walls.MIN_WEB_MM) - walls.EPS
                else "fail",
                "measured_mm": min(check["thicknesses_mm"]),
            }
        except shell.ShellError as exc:
            checks["shell_geometry"] = {"status": "unverified", str(exc): True}
        except Exception:  # noqa: BLE001 - no credit on incomplete shell evidence
            checks["shell_geometry"] = {"status": "unverified"}
    if cubics.standalone(case["steps"]):
        shape = case["steps"][0]["shape"]
        try:
            check = cubics.inspect(cubics.targets(shape), complete=True)
            if check["status"] == "pass":
                cubics.validate_solid(shape, result["facts"], check)
            checks["bezier_geometry"] = check
        except Exception:  # noqa: BLE001 - incomplete measurements cannot certify a curve
            checks["bezier_geometry"] = {"status": "unverified"}
    if "required_cubics" in case and result["structure"] == "pass":
        checks["required_cubics"] = cubics.inspect(case["required_cubics"])
    if "minimum_panel_radius_mm" in case:
        checks["panel_radius"] = radii.screen(
            case["steps"], case["minimum_panel_radius_mm"]
        )
    if loft.standalone(case["steps"]):
        shape = case["steps"][0]["shape"]
        try:
            checks["loft_geometry"] = loft.inspect(shape)
            loft.validate(shape, result["facts"], checks["loft_geometry"])
        except loft.LoftError as exc:
            checks["loft_geometry"] = {"status": "unverified", str(exc): True}
    if routes.standalone(case["steps"]):
        shape = case["steps"][0]["shape"]
        try:
            checks["sweep_geometry"] = routes.inspect(
                routes.targets(shape), complete=True
            )
            if checks["sweep_geometry"]["status"] == "pass":
                routes.validate_sweep(shape, result["facts"], checks["sweep_geometry"])
        except Exception:  # noqa: BLE001 - incomplete STEP evidence cannot certify a route
            checks["sweep_geometry"] = {"status": "unverified"}
    if "required_bends" in case and result["structure"] == "pass":
        try:
            checks["required_bends"] = routes.inspect(case["required_bends"])
        except Exception:  # noqa: BLE001 - unknown surfaces do not constitute a match
            checks["required_bends"] = {"status": "unverified"}
    if trace[-1]["op"] in finishing.OPS:
        try:
            checks["edge_finish"] = finishing.verify(path, case["steps"], trace)
        except Exception:  # noqa: BLE001 - never authorize an unverified finish
            checks["edge_finish"] = {"status": "unverified"}
    if "required_finishes" in case and result["structure"] == "pass":
        checks["required_finishes"] = finishing.inspect(case["required_finishes"])
    if "required_arcs" in case and result["structure"] == "pass":
        checks["required_arcs"] = brep.inspect_arcs(case["required_arcs"])
    if "through_bores" in case and result["structure"] == "pass":
        try:
            checks.update(bores.inspect(case["through_bores"], case["spec"]["bounds"]))
        except Exception:  # noqa: BLE001 - no inferred pass on unsupported topology
            checks["through_bores"] = {"status": "unverified"}
    if case.get("preview") and "faces" in case:
        result["face_page"] = face_page(case["faces"])
    if case.get("preview") and "arcs" in case and result["structure"] == "pass":
        result["arc_page"] = brep.circle_page(case["arcs"])
    if case.get("preview") and "edges" in case and result["structure"] == "pass":
        result["edge_page"] = finishing.page(case["edges"])
    comparison = compare(result["facts"]["bounds"], tools)
    if "required_walls" in case and result["structure"] == "pass":
        try:
            checks["required_walls"] = thickness.inspect(case["required_walls"])
        except Exception:  # noqa: BLE001 - never accept incomplete measurements
            checks["required_walls"] = {"status": "unverified"}
    if "required_sections" in case and result["structure"] == "pass":
        try:
            checks["required_sections"] = stations.inspect(
                case["required_sections"], result["facts"]["bounds"]
            )
        except Exception:  # noqa: BLE001 - incomplete cuts never establish a section
            checks["required_sections"] = {"status": "unverified"}
    ineffective = [s["id"] for s in trace if not s["effective"]]
    checks["effective_steps"] = {
        "status": "fail" if ineffective else "pass",
        "ineffective": ineffective,
    }
    if verdict(checks) == "pass" or (
        case.get("preview") and result["structure"] == "pass"
    ):
        try:
            wall = walls.screen(
                case.get("minimum_web_mm", walls.MIN_WEB_MM),
                bends=any("sweep" in op for op in trace),
                ruled=any("loft" in op for op in trace),
                cubics=any("bezier" in op for op in trace),
                cones=shell.active(case["steps"])
                or any(op["shape"][0] == "bezierturn" for op in trace),
            )
        except Exception:  # noqa: BLE001 - do not publish on failed kernel evidence
            wall = {"status": "unverified"}
        planar = (
            wall["status"] == "fail"
            and wall["cylindrical_faces"] == 0
            and not wall.get("toroidal_faces")
            and not wall.get("spline_pair_faces")
            and not wall.get("conical_faces")
        )
        checks["thin_planar_web" if planar else "wall_screen"] = wall
    if "billet_milling" in case and result["structure"] == "pass":
        try:
            checks["billet_milling"] = milling.inspect(
                case["billet_milling"], result["facts"], case["spec"]["bounds"], tools
            )
        except Exception:  # noqa: BLE001 - no clearance credit on a kernel failure
            checks["billet_milling"] = {"status": "unverified"}
    status = verdict(checks)
    if comparison["status"] == "disagreement" or (
        (status == "pass" or case.get("preview"))
        and comparison["status"] != "consistent"
    ):
        status = "unverified"
    if case.get("preview") and "discover_access" in case and status == "pass":
        try:
            result["discovery"] = discovery.inspect(
                case["discover_access"], result["facts"], case["spec"]["bounds"], tools
            )
            # Keep source correspondence evidence local, not in author feedback.
            for feature in result["discovery"].get("features", []):
                if "floor_trims_mm" in feature:
                    trims = feature.pop("floor_trims_mm")
                    if result["discovery"]["total"] == 1:
                        result["floor_trims_mm"] = trims
        except Exception:  # noqa: BLE001 - an optional preview never establishes access
            result["discovery"] = {"status": "unverified"}
    if case.get("preview") and "sections" in case:
        try:
            result["sections"] = sections(case, result["facts"]["bounds"])
        except Exception:  # noqa: BLE001 - optional inspection cannot certify a shape
            result["sections"] = {}
    return {
        **result,
        "case_id": key(
            {
                k: case[k]
                for k in (
                    "steps",
                    "values",
                    "spec",
                    "minimum_web_mm",
                    "billet_milling",
                    "through_bores",
                    "required_finishes",
                    "required_arcs",
                    "required_bends",
                    "required_sections",
                    "required_walls",
                    "required_cubics",
                    "minimum_panel_radius_mm",
                    "discover_access",
                )
                if k in case
            }
        ),
        "step_sha256": sha256(stable_step(path.read_bytes())).hexdigest(),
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
