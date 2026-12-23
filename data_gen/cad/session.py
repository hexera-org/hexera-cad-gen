"""Reference-free offline design sessions. Only the final evaluator sees the task."""

import subprocess
import sys
from copy import deepcopy
from hashlib import sha256
from itertools import product
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import author, bezier, loft, privacy
from ..cases import measurement_key
from ..crosscheck import validate_comparison
from ..inspect import geometry_checks, requirements
from ..program import identifier, number
from ..recheck import stable_step
from ..run import attempt, write
from ..strict import key, loads
from . import (
    batch,
    bores,
    brep,
    critic,
    cubics,
    discovery,
    edits,
    explore,
    finishing,
    milling,
    radii,
    redesign,
    routes,
    shell,
    stations,
    thickness,
    walls,
)
from .history import session_history, setting
from .language import VERSION, FeatureError, gauges, lower
from .repair import fit, patch, search
from .slices import PLANES, sheet

TOOLS = (
    "Choose the architecture and return one JSON action per turn. "
    'Start with {"tool":"build","program":[{"id":"stock","op":"add","shape":[...]}]} or explore. '
    "Use 1..64 steps; first add, then add or cut, optionally finish last. Unique lowercase identifiers. "
    + author.PRIMITIVES.removesuffix(
        "Use every parameter by exact string reference $name. No expressions. "
    )
    + 'Use every parameter. Dimensions accept $name or formula strings like "=diameter/2+wall". '
    "Use plain variable names in formulas, arithmetic (+ - * and compact division like diameter/2), parentheses, sin and cos in degrees. "
    "Optional step field repeat is a positive integer or $count. idx is zero-based within that step. "
    'Example: {"id":"row","op":"cut","repeat":4,"shape":["z","=5+idx*10",6,-1,12,2]}. '
    "Maximum 64 expanded steps. source_indices maps expanded steps to zero-based source features. "
    'Immediately after one unrepeated solid add you may use {"id":"hollow","op":"shell","shape":["walls",thickness,1]}. Inward normal thickness; append 0..6 distinct sorted literal face roles to open, omit for sealed. 0=start cap, 1=end cap. For box, rotbox, prism, convex hole-free profile/profile3d or planar-sided two-station loft (max 12 corners), side 2+i follows edge i to i+1; box order -Y,+X,+Y,-X. Open faces must not touch. Round cylinders, frustums and solid sweeps allow caps only. Further adds, cuts or finishes may follow. '
    'Preview candidate convex 90-degree straight edges with edges:{"direction":[0,0,1]} plus optional near, within (midpoint distance in mm) and offset. '
    'End with up to 8 sequential fillet, chamfer or inner_fillet steps (16 edges total). Example: {"id":"round","op":"fillet","shape":["edges",2,0,0,1,4]} uses radius or equal-leg chamfer size, direction XYZ and exact expected count on the current solid. Append cx,cy,cz,within for midpoint filtering. For concave right-angle corners use inner_fillet (adds material); query edges with concave:true. Use isolated full-length edges with square ends; earlier finishes must survive intact. On finished parts fit only finish size (slot 1); use repair for other changes. '
    "For any sketch plane use [profile3d,x,y,z,height,nx,ny,nz,ux,uy,uz,n,u1,v1,...]. Project the U hint onto the plane; V = normal cross U. "
    'Optional feature constraints on all sketches solve literal seed vertices (zero-based across loops). Example triangle: [["at",0,0,0],["horizontal",0,1],["du",0,1,8],["vertical",0,2],["dv",0,2,4]]. '
    'On arcprofile or arcprofile3d use ["radius",a,b,r] on a directed arc and ["smooth",a,b,c] for forward tangency at b on consecutive edges. Bulges are fixed literals when constrained. Other segment rules use chords. '
    'Inspect circular STEP edges with arcs:{} or arcs:{"near":[0,0,0],"within":5,"offset":0} filtering by circle center. '
    'On bezier sketches constrain every point including both handles. Use ["smooth",incoming,anchor,outgoing] with the immediately preceding and following point indices at a cubic join for forward tangency. Use midpoint(anchor,incoming,outgoing) for equal handles between cubics. '
    'Test the final part with required_walls:[{"id":"floor","shape":["wall",x,y,z,dx,dy,dz,thickness],"tolerance_mm":0.01}]. Start inside a face, point inward normal to both walls, avoid edges. '
    'Verify complete cubic STEP trims with required_cubics:[{"id":"rim","shape":["cubic",ax,ay,az,bx,by,bz,cx,cy,cz,dx,dy,dz],"minimum_radius_mm":2}] in world coordinates including handles B,C; either direction. Radius floor optional. '
    "On a standalone nurbs solid only, minimum_panel_radius_mm screens absolute principal curvatures throughout every prescribed side panel. It does not check joins or cutter access. "
    'Use required_sections:[{"id":"waist","shape":["station",cx,cy,cz,nx,ny,nz,area,components,holes],"area_tolerance_mm2":0.01,"center_tolerance_mm":0.01}] to check STEP cross sections through desired centroid C normal to N. '
    'For sweep elbows inspect faces:{"kind":"Torus"}. Test complete bends with required_bends:[{"id":"turn","shape":["bend",cx,cy,cz,nx,ny,nz,ux,uy,uz,major,minor,degrees,inward]}]. N is unit bend plane normal, U the perpendicular unit radial at mid-turn, inward is 1 for a bore and 0 outside. '
    "Use exactly two independent scalar equations per vertex. at, midpoint(point,end1,end2), mirror_u or mirror_v(pair,axis position) count twice. Other rules: u/v(vertex,value), du/dv/length(pair,value), horizontal/vertical(pair), equal/parallel/perpendicular(two pairs). Targets allow formulas. "
    "tangent(a,b,cu,cv,signed_radius) places a line segment tangent to a datum circle, positive when center lies left of a to b. At most 192 constrained vertices after expansion. "
    + "Build replaces the whole design. To change named steps or append new ones, use "
    '{"tool":"edit","steps":[...]} with complete steps. To measure again use {"tool":"inspect"}. '
    'After building, prefer one {"tool":"batch","calls":[{"tool":"inspect","values":{...}},{"tool":"preview","steps":[...],"faces":{}}]} for 2..4 independent checks across settings or trial edits. Each starts from previous; preview uses edit syntax but does NOT change previous. Optional top-level regions are shared unless overridden. Results are in feedback.results in call order, zero-based; check each status, including invalid or unverified. Batch sections give measurements only. Combine queries on one geometry in a single inspect. Use a later edit or repair to apply a change; never nest batches or submit inside one. '
    'Use {"tool":"restore","turn":N} to return to an earlier build or edit and remeasure. '
    "Any of these may include faces ({} or filters kind e.g. Cylinder or Plane, normal:[x,y,z] for outward planar normals, loops for boundary loop count, near:[x,y,z] with within in mm for centroid distance, offset for pages of 12), values (complete parameter assignment) and regions "
    '({"id":"clearance","expect":"void" or "material","shape":[...]} with optional repeat and local idx, up to 16 expanded regions). '
    'Request STEP cross-sections with sections e.g. {"z":3,"y":10} (one interior coordinate in mm per axis). '
    "Cylinder faces report axis, diameter and inward (hole vs outer wall). Optional minimum_web_mm can tighten the default 0.5 mm wall screen. "
    'For machining from solid stock, request billet_milling:{} to detect sealed cavities or billet_milling:{"access":[{"id":"seat","tip_mm":[10,10,2],"from":["zmax","zmin"],"cutter_radius_mm":1,"stickout_mm":6,"holder_radius_mm":5,"holder_clearance_mm":0.1}]} to also test straight tool clearance from alternative envelope sides to a flat tip. This does not certify machinability. '
    'For interior tips with unrestricted approach, "from":"auto" tests all six sides of the imported solid (24 routes total per setting). '
    'Inspect with discover_access:{"tools":[{"cutter_radius_mm":2,"stickout_mm":6,"holder_radius_mm":5,"holder_clearance_mm":0.25}]} for axial bores and line/arc pocket floors with islands. Compare 1..4 tools. Read discovery separately from checks. A floor obstruction vetoes a clear centerline. Reuse discovery.suggested as billet_milling or add tool:repair and protective regions to discovery.repair_trial. Recheck moving targets. Not a toolpath. '
    "For pocket reach add minimum_floor_fraction:0.99 inside discover_access; optional single_entry:true requires a connected cutter-center region. Use this also on explore to screen designs and compare worst residual area. Inspect trial coverage, missed points and entries. Suggested access rechecks entries only, not coverage. "
    "For one pocket add staged:true inside discover_access for up to four tools in supplied order. Optional maximum_residual_mm3 caps projected uncut stock. Read discovery.plan for the fewest passing tools, stages for incremental volumes; individual trials qualify sweeps only. single_entry applies per tool. On redesign prefer tooling alone (selected=0 and status=pass) before geometry edits. "
    "For one stack of 2..4 nested axis-aligned rectangular pockets in box stock add stepped:true with staged:true. Check discovery.plan from mouth to bottom, one cutter per level. The minimum fraction applies to each exposed floor and the residual cap to all layers together. "
    "For a shared opening with branches, concave or line/arc contours, use staged:true,cavity_tree:true instead of stepped. Supports 2..4 pocket nodes in box stock. Optional roughing_radius_mm prioritizes final residual then minimizes stock cut below that radius with up to two passes per node. Add residual_map:true to locate layer remnants after each pass. Optional maximum_remnant_mm3 caps each final mapped region; with roughing it prioritizes least fine cutting within limits. Read finish corrections by rough remnant index. Centroids are not entry points. With that cap, redesign can round over-limit right-angle corners of a named box or polygon mouth, adding material only inside change_windows. Use explore for other alternatives. "
    "For a mapped cavity tree with holder_level:0, set holder_relief:true on redesign to move one polygon mouth wall outward for a rectangular child. This permits removal only inside change_windows. With maximum_remnant_mm3, optionally supply separate rounding_windows on redesign to authorize subsequent corner additions if relief alone leaves over-limit remnants. "
    'With holder_relief:true, use relocate:{"id":"seat","windows":[shape,...]} to compare widening with translating a movable box child. Add split:true inside relocate to also try sharing relief across both features. With split:true, add adaptive:true for unequal box-window limits. Only adaptive splitting can combine relocation with rounding_windows and maximum_remnant_mm3. The separate seat windows must cover both added and removed material. Protect required interfaces with gauges. '
    'For straight full-span holes, use through_bores:[{"id":"port","shape":["z",10,15,0,6,2],"center_tolerance_mm":0.02,"diameter_tolerance_mm":0.01}]. Include all openings on the two end planes. '
    'With >=3 calls left, compare 2..4 different complete architectures in parallel: {"tool":"explore","programs":[[step,...],[step,...]],"regions":[...]}. May include "previous" as a program. Use shared functional regions (required), optionally billet_milling or other engineering checks. Samples up to 3 public settings. No values, pages or sections. Does not change previous. Check candidates by zero-based index; frontier minimizes measured volume, faces, expanded operations and shared access directions among passes. Use {"tool":"promote","turn":N,"index":I} on a saved pass to recheck and replace previous. Submit separately. '
    'For a measured defect, use {"tool":"repair","patches":[[step],[step,step]],"regions":[...]} with 1..3 alternative named edits, each relative to previous. '
    'For a single pocket use {"tool":"redesign","id":"recess","discover_access":{"tools":[tool_spec],"minimum_floor_fraction":0.99,"single_entry":true},"regions":[...],"change_windows":[shape,...]}. Target a box or literal polygon cut. Protect both material and void. Tries rounding, widening or island translation, keeps the smallest passing STEP change inside fixed windows. May add AND remove material. selected=0 keeps previous. '
    "For machining repairs, optional removal_windows:[shape,...] requires a full pass, only removal inside those fixed volumes and no added material; minimize peak then total STEP removal. Requires billet_milling access. "
    "Optional max_directions (1..6) beside access limits the joint entry sides. Include your own billet_milling screen in repair or fit to prevent losing accessible targets. "
    "Use dimensional gauges covering both required material and void. The incumbent and edits compete across up to 3 public settings; no tested gauge may worsen. selected=0 keeps previous, 1 is the first patch. "
    'For dimension search use {"tool":"fit","variables":[{"id":"row","slot":2,"choices":[4,5,6]}],"regions":[...]}. '
    "Each variable replaces one shape array slot (1 is first coordinate) with a number, parameter reference or formula from 2..8 choices. Up to 4 variables and 512 combinations. Only shortlisted candidates undergo repair checks. "
    'For constrained profiles, fit a target with {"id":"window","constraint":2,"slot":3,"choices":[8,10]}; both constraint and slot are zero-based, never vary vertex references or seeds. '
    "Bounds are required exact [xmin,ymin,zmin,xmax,ymax,zmax]. Aim for one solid. "
    "Check functional requirements yourself. A preview is not acceptance. "
    'Return {"tool":"submit"} to freeze the last design for independent evaluation.'
)


def fields(obj, required, optional=()):
    if (
        not isinstance(obj, dict)
        or not set(required) <= obj.keys()
        or obj.keys() - set(required) - set(optional)
    ):
        raise ValueError("invalid fields")


_ABSENT = object()
_QUERIES = [
    "values",
    "regions",
    "faces",
    "edges",
    "arcs",
    "sections",
    "discover_access",
    "through_bores",
    "minimum_web_mm",
    "billet_milling",
    "required_bends",
    "required_sections",
    "required_walls",
    "required_cubics",
    "minimum_panel_radius_mm",
]


def _inspection(options, values, bounds, *, preview=False):
    extra = {}
    if "minimum_panel_radius_mm" in options:
        radius = number(options["minimum_panel_radius_mm"])
        if radius < 0.001:
            raise ValueError("invalid panel radius")
        extra["minimum_panel_radius_mm"] = radius
    if "required_cubics" in options:
        extra["required_cubics"] = cubics.contract(options["required_cubics"], values)
    if "required_walls" in options:
        extra["required_walls"] = thickness.contract(options["required_walls"], values)
    if "required_sections" in options:
        extra["required_sections"] = stations.contract(
            options["required_sections"], values
        )
    if "required_bends" in options:
        extra["required_bends"] = routes.contract(options["required_bends"], values)
    if "billet_milling" in options:
        extra["billet_milling"] = milling.contract(
            options["billet_milling"], values, bounds
        )
    if "minimum_web_mm" in options:
        minimum = number(options["minimum_web_mm"])
        if minimum < walls.MIN_WEB_MM:
            raise ValueError("cannot weaken the wall screen")
        extra["minimum_web_mm"] = minimum
    if "through_bores" in options:
        extra["through_bores"] = bores.contract(
            options["through_bores"], values, bounds, preview=preview
        )
    return extra


def measure(
    program,
    bounds,
    values,
    regions,
    root,
    faces=_ABSENT,
    sections=_ABSENT,
    edges=_ABSENT,
    arcs=_ABSENT,
    discover_access=_ABSENT,
    **inspection,
):
    if not isinstance(values, dict) or len(values) > 6:
        raise ValueError("invalid values")
    for name, value in values.items():
        identifier(name)
        number(value)
    regions = gauges(regions, values, preview=True)
    if regions:
        requirements({"bounds": bounds, "regions": regions}, values)
    elif (
        not isinstance(bounds, list)
        or len(bounds) != 6
        or any(
            number(a) >= number(b) for a, b in zip(bounds[:3], bounds[3:], strict=True)
        )
    ):
        raise ValueError("invalid envelope")
    solutions = []
    steps, sources = lower(program, values, solutions=solutions)
    fields(
        inspection,
        [],
        [
            "through_bores",
            "minimum_web_mm",
            "billet_milling",
            "required_bends",
            "required_sections",
            "required_walls",
            "required_cubics",
            "minimum_panel_radius_mm",
        ],
    )
    case = {
        **_inspection(inspection, values, bounds, preview=True),
        "id": "preview",
        "steps": steps,
        "values": values,
        "spec": {"bounds": bounds, "regions": regions},
    }
    if discover_access is not _ABSENT:
        case["discover_access"] = discovery.contract(discover_access)
    for query in (arcs, edges, faces):
        if query is _ABSENT:
            continue
        if (
            not isinstance(query, dict)
            or type(query.get("offset", 0)) is not int
            or not 0 <= query.get("offset", 0) <= 100000
            or ("near" in query) != ("within" in query)
        ):
            raise ValueError("invalid topology query")
        if "near" in query:
            if (
                not isinstance(query["near"], list)
                or len(query["near"]) != 3
                or number(query["within"]) < 0
            ):
                raise ValueError("invalid search location")
            for coordinate in query["near"]:
                number(coordinate)
    if arcs is not _ABSENT:
        fields(arcs, [], ["near", "within", "offset"])
        case["arcs"] = arcs
    if edges is not _ABSENT:
        fields(edges, ["direction"], ["near", "within", "offset", "concave"])
        if type(edges.get("concave", False)) is not bool:
            raise ValueError("invalid edge orientation")
        direction = edges["direction"]
        if (
            not isinstance(direction, list)
            or len(direction) != 3
            or sum(number(v) ** 2 for v in direction) < 1e-16
        ):
            raise ValueError("invalid edge query")
        case["edges"] = edges
    if faces is not _ABSENT:
        fields(faces, [], ["kind", "near", "within", "offset", "normal", "loops"])
        if "normal" in faces:
            normal = faces["normal"]
            if (
                faces.get("kind", "Plane") != "Plane"
                or not isinstance(normal, list)
                or len(normal) != 3
                or sum(number(v) ** 2 for v in normal) < 1e-16
            ):
                raise ValueError("invalid planar normal")
        if "loops" in faces and (
            type(faces["loops"]) is not int or not 1 <= faces["loops"] <= 4096
        ):
            raise ValueError("invalid boundary loop count")
        if "kind" in faces and faces["kind"] not in (
            "Plane",
            "Cylinder",
            "Cone",
            "Sphere",
            "Torus",
            "BSpline surface",
            "Surface of Revolution",
            "Unknown",
        ):
            raise ValueError("unsupported surface type")
        case["faces"] = faces
    if sections is not _ABSENT:
        fields(sections, [], PLANES)
        if not sections:
            raise ValueError("empty section request")
        for axis, coordinate in sections.items():
            i = "xyz".index(axis)
            if not bounds[i] < number(coordinate) < bounds[i + 3]:
                raise ValueError("section outside envelope")
        case["sections"] = sections
    row = attempt(case, root, 30, preview=True)
    result = privacy.observations(
        {
            "status": row["status"],
            "source_indices": sources,
            **(
                {
                    "bezier_error": {
                        **row["bezier_error"],
                        "source_index": sources[row["bezier_error"]["operation_index"]],
                    }
                }
                if "bezier_error" in row
                else {}
            ),
            **(
                {"shell_error": {**row["shell_error"], "source_index": 1}}
                if "shell_error" in row
                else {}
            ),
            **(
                {
                    "loft_error": {
                        **row["loft_error"],
                        "source_index": sources[row["loft_error"]["operation_index"]],
                    }
                }
                if "loft_error" in row
                else {}
            ),
            **(
                {
                    "sweep_error": {
                        **row["sweep_error"],
                        "source_index": sources[row["sweep_error"]["operation_index"]],
                    }
                }
                if "sweep_error" in row
                else {}
            ),
            **({"sketch_solutions": solutions} if solutions else {}),
            **({"face_page": row["face_page"]} if "face_page" in row else {}),
            **({"edge_page": row["edge_page"]} if "edge_page" in row else {}),
            **({"arc_page": row["arc_page"]} if "arc_page" in row else {}),
            **(
                {
                    "finish_error": {
                        **row["finish_error"],
                        "source_index": sources[row["finish_error"]["operation_index"]],
                    }
                }
                if "finish_error" in row
                else {}
            ),
            "values": values,
            "facts": row.get("facts"),
            "checks": row.get("checks"),
            "delta_mm3": [s["delta_mm3"] for s in row.get("trace", [])],
            "ineffective_indices": [
                i for i, s in enumerate(row.get("trace", [])) if not s["effective"]
            ],
        }
    )
    if discover_access is not _ABSENT:
        result["discovery"] = discovery.feedback(
            row.get("discovery") if row["status"] == "pass" else None,
            case["discover_access"]["tools"],
            bounds,
            program,
            query=case["discover_access"],
            facts=row.get("facts"),
        )
    sweeps = [
        {"operation_index": i, "source_index": sources[i], **step["sweep"]}
        for i, step in enumerate(row.get("trace", []))
        if "sweep" in step
    ]
    if sweeps:
        result["sweeps"] = sweeps
    lofts = [
        {"operation_index": i, "source_index": sources[i], **s["loft"]}
        for i, s in enumerate(row.get("trace", []))
        if "loft" in s
    ]
    if lofts:
        result["lofts"] = lofts
    curves = [
        {"operation_index": i, "source_index": sources[i], **s["bezier"]}
        for i, s in enumerate(row.get("trace", []))
        if "bezier" in s
    ]
    if curves:
        result["beziers"] = curves
    if shell.active(steps):
        check = (result.get("checks") or {}).get("shell_geometry")
        if check and check.get("status") == "pass":
            data = row["trace"][1]["shell"]
            result["checks"]["shell_geometry"] = {
                "status": "pass",
                "matched_faces": len(check["faces"]),
                "thickness_mm": data["thickness_mm"],
                "thicknesses_mm": check["thicknesses_mm"],
                "open_roles": data["open_roles"],
                "removed_mm3": data["removed_mm3"],
                "excess_mm3": check["excess_mm3"],
                "missing_mm3": check["missing_mm3"],
            }
    for name in ("sweep_geometry", "required_bends", "loft_geometry"):
        check = (result.get("checks") or {}).get(name)
        if check and "faces" in check:
            # Keep per-face evidence on disk; use paged face queries for details.
            measured = check.pop("faces")
            check["matched_faces"] = len(measured)
            if name == "loft_geometry" and case["steps"][0]["shape"][0] in (
                "skin",
                "nurbs",
            ):
                samples = [
                    sample for face in measured for sample in face.get("samples", [])
                ]
                check["differential_samples"] = len(samples)
                if samples:
                    check["sampled_max_abs_curvature_per_mm"] = max(
                        abs(k) for s in samples for k in s[6:]
                    )
    finish = (result.get("checks") or {}).get("edge_finish", {})
    for stage in finish.get("stages", []):
        # No raw identifiers or digests in the feedback; use the source index.
        stage.pop("feature", None)
        stage.pop("step_sha256", None)
        stage["source_index"] = sources[stage["operation_index"]]
    if "sections" in case:
        panels = row.get("sections", {})
        if panels:
            image = sheet(panels)
            (root / "sections.png").write_bytes(image)
        result["sections"] = panels
    return result


def _exploration_contract(options, values, bounds):
    spec = {
        "bounds": bounds,
        "regions": gauges(options["regions"], values, preview=True),
    }
    requirements(spec, values)
    case = {"spec": spec, **_inspection(options, values, bounds, preview=True)}
    if "discover_access" in options:
        query = discovery.contract(options["discover_access"])
        if "minimum_floor_fraction" not in query:
            raise ValueError("exploration needs a shared floor coverage threshold")
        case["discover_access"] = query
    return case


def act(action, previous, public, root):
    tool = action["tool"]
    if tool == "redesign":
        fields(
            action,
            ["tool", "id", "discover_access", "regions", "change_windows"],
            [
                "billet_milling",
                "minimum_web_mm",
                "holder_relief",
                "rounding_windows",
                "relocate",
            ],
        )
        return redesign.run(
            previous, action, public, root, _exploration_contract, _confirmed
        )
    if tool == "batch":
        fields(action, ["tool", "calls"], ["regions"])
        regions = action.get("regions", [])
        if not isinstance(regions, list) or len(regions) > 16:
            raise ValueError("invalid shared gauges")
        privacy.check_payload(regions)
        return previous, batch.previews(
            action["calls"], previous, public, root, _preview, regions
        )
    if tool == "fit":
        fields(action, ["tool", "variables", "regions"], ["billet_milling"])
        return fit(previous, action, public, root, measure)
    if tool == "repair":
        fields(
            action,
            ["tool", "patches", "regions"],
            ["billet_milling", "removal_windows"],
        )
        return search(previous, action, public, root, measure, confirm=_confirmed)
    return _preview(action, previous, public, root)


def _preview(action, previous, public, root):
    tool = action["tool"]
    extra = {"build": ["program"], "edit": ["steps"], "inspect": []}[tool]
    fields(action, ["tool", *extra], _QUERIES)
    program = action.get("program", previous)
    if tool == "edit":
        program = patch(previous, action["steps"])
    params = public["parameters"]
    values = action.get("values", {k: v[0] for k, v in params.items()})
    fields(values, params)
    if any(number(v) not in params[k] for k, v in values.items()):
        raise ValueError("outside public grid")
    privacy.check_payload(program)
    result = measure(
        program,
        public["bounds"],
        values,
        action.get("regions", []),
        root,
        **{
            k: action[k]
            for k in _QUERIES
            if k in action and k not in ("values", "regions")
        },
    )
    result["requested_regions"] = action.get("regions", [])
    privacy.check_payload(result)
    return program, result


def validate_public(public):
    fields(public, ["brief", "parameters", "bounds"])
    if not isinstance(public["brief"], str) or not public["brief"].strip():
        raise ValueError("invalid task")
    privacy.check_payload(public)
    bounds = public["bounds"]
    if (
        not isinstance(bounds, list)
        or len(bounds) != 6
        or any(
            number(a) >= number(b) for a, b in zip(bounds[:3], bounds[3:], strict=True)
        )
    ):
        raise ValueError("invalid public bounds")
    params = public["parameters"]
    if not isinstance(params, dict) or len(params) > 6:
        raise ValueError("invalid parameters")
    for name, axis in params.items():
        identifier(name)
        if (
            not isinstance(axis, list)
            or not 1 <= len(axis) <= 8
            or len(set(map(number, axis))) != len(axis)
        ):
            raise ValueError("invalid axis")
    if prod(map(len, params.values())) > 64:
        raise ValueError("too many assignments")


def validate(task):
    fields(task, ["schema", "public", "private"])
    if task["schema"] != "data-gen/task/1":
        raise ValueError("invalid task schema")
    public = task["public"]
    validate_public(public)
    params = public["parameters"]
    fields(
        task["private"],
        ["regions"],
        [
            "openings",
            "topology",
            "rectangular_pocket",
            "coaxial_taper",
            "through_bores",
            "required_finishes",
            "required_arcs",
            "required_bends",
            "required_sections",
            "required_walls",
            "required_cubics",
            "minimum_panel_radius_mm",
            "minimum_web_mm",
            "edit_scopes",
            "billet_milling",
        ],
    )
    spec = {"bounds": public["bounds"], **task["private"]}
    if "edit_scopes" in spec:
        spec["edit_scopes"] = edits.contracts(spec["edit_scopes"], params)
    grid = [dict(zip(params, vals, strict=True)) for vals in product(*params.values())]
    for values in grid:
        _case_spec(spec, values)
    return grid, spec


def _case_spec(spec, values):
    basic = {
        k: v
        for k, v in spec.items()
        if k
        not in (
            "through_bores",
            "minimum_web_mm",
            "billet_milling",
            "edit_scopes",
            "required_finishes",
            "required_arcs",
            "required_bends",
            "required_sections",
            "required_walls",
            "required_cubics",
            "minimum_panel_radius_mm",
        )
    }
    basic["regions"] = gauges(spec["regions"], values)
    requirements(basic, values)
    case = {"spec": basic, **_inspection(spec, values, spec["bounds"])}
    if "required_arcs" in spec:
        case["required_arcs"] = brep.arc_contract(spec["required_arcs"], values)
    if "required_finishes" in spec:
        case["required_finishes"] = finishing.contract(
            spec["required_finishes"], values
        )
    return case


def _confirmed(case, row, root):
    """A worker status alone cannot authorize release of a STEP artifact."""
    payload = {k: v for k, v in case.items() if k != "id"}
    spec = case["spec"]
    checks = row["checks"]
    facts = row["facts"]
    structure, basic = geometry_checks(facts, spec["bounds"], spec, row["before"])
    expected = {
        *basic,
        "wall_screen",
        "effective_steps",
        *("region:" + r["id"] for r in spec["regions"]),
        *("openings:" + side for side in spec.get("openings", {})),
        *("bore:" + b["id"] for b in case.get("through_bores", [])),
        *("bore_count:" + b["shape"][0] for b in case.get("through_bores", [])),
        *(k for k in ("rectangular_pocket", "coaxial_taper") if k in spec),
    }
    if shell.active(case["steps"]):
        expected.update(("shell_geometry", "shell_minimum"))
        shell.validate(
            root / case["id"] / "part.step",
            case["steps"],
            row["trace"],
            checks["shell_geometry"],
            facts,
        )
        minimum = min(checks["shell_geometry"]["thicknesses_mm"])
        if (
            minimum < case.get("minimum_web_mm", walls.MIN_WEB_MM) - walls.EPS
            or checks["shell_minimum"]["measured_mm"] != minimum
        ):
            raise ValueError("invalid shell thickness check")
    if cubics.standalone(case["steps"]):
        expected.add("bezier_geometry")
        if checks["wall_screen"]["other_faces"] or checks["wall_screen"][
            "spline_faces"
        ] != len(row["trace"][0]["bezier"]["peak_curvatures_per_mm"]):
            raise ValueError("incomplete bezier wall screen")
        cubics.validate_solid(
            case["steps"][0]["shape"], facts, checks["bezier_geometry"]
        )
    if "required_cubics" in case:
        expected.add("required_cubics")
        cubics.validate(case["required_cubics"], checks["required_cubics"])
    if "minimum_panel_radius_mm" in case:
        expected.add("panel_radius")
        actual = radii.screen(case["steps"], case["minimum_panel_radius_mm"])
        if actual["status"] != "pass" or key(actual) != key(checks["panel_radius"]):
            raise ValueError("incorrect panel radius evidence")
    if loft.standalone(case["steps"]):
        expected.add("loft_geometry")
        if (
            checks["wall_screen"]["other_faces"] != 0
            or checks["wall_screen"]["spline_faces"] != facts["faces"] - 2
        ):
            raise ValueError("incomplete loft wall screen")
        loft.validate(case["steps"][0]["shape"], facts, checks["loft_geometry"])
    if routes.standalone(case["steps"]):
        expected.add("sweep_geometry")
        if (
            checks["wall_screen"]["analytic_faces"] != facts["faces"]
            or checks["wall_screen"]["other_faces"] != 0
        ):
            raise ValueError("incomplete sweep wall screen")
        routes.validate_sweep(
            case["steps"][0]["shape"], facts, checks["sweep_geometry"]
        )
    if "required_walls" in case:
        expected.add("required_walls")
        thickness.validate(case["required_walls"], checks["required_walls"])
    if "required_sections" in case:
        expected.add("required_sections")
        stations.validate(case["required_sections"], checks["required_sections"])
    if "required_bends" in case:
        expected.add("required_bends")
        routes.validate(case["required_bends"], checks["required_bends"])
    if "required_arcs" in case:
        expected.add("required_arcs")
        brep.validate_arcs(case["required_arcs"], checks["required_arcs"])
    if "billet_milling" in case:
        expected.add("billet_milling")
        milling.validate_pass(
            case["billet_milling"], facts, spec["bounds"], checks["billet_milling"]
        )
    if "required_finishes" in case:
        expected.add("required_finishes")
        if checks["required_finishes"]["matched_faces"] != len(
            case["required_finishes"]
        ):
            raise ValueError("invalid finish count")
    if case["steps"][-1]["op"] in finishing.OPS:
        expected.add("edge_finish")
        finishing.validate_sequence(case["steps"], row["trace"], checks["edge_finish"])
        if "stages" in checks["edge_finish"]:
            finishing.confirm_artifacts(root / case["id"], checks["edge_finish"])
    if (
        row["case_id"] != key(payload)
        or structure != "pass"
        or row["structure"] != "pass"
        or checks.keys() != expected
        or any(c["status"] != "pass" for c in checks.values())
        or any(checks[k] != v for k, v in basic.items())
        or checks["wall_screen"]["minimum_mm"]
        != case.get("minimum_web_mm", walls.MIN_WEB_MM)
        or checks["effective_steps"]["ineffective"]
        or row["crosscheck"]["status"] != "consistent"
    ):
        raise ValueError("inconsistent release checks")
    for step, record in zip(case["steps"], row["trace"], strict=True):
        if (step["op"] == "shell") != ("shell" in record):
            raise ValueError("inconsistent shell trace")
        routes.verify_trace(step, record)
        if step["shape"][0] in bezier.KINDS:
            if key(record["bezier"]) != key(bezier.properties(step["shape"])):
                raise ValueError("invalid bezier properties")
        elif "bezier" in record:
            raise ValueError("unexpected bezier evidence")
        if step["shape"][0] in loft.KINDS:
            if key(record["loft"]) != key(loft.properties(step["shape"])):
                raise ValueError("invalid loft properties")
        elif "loft" in record:
            raise ValueError("unexpected loft evidence")
        if record["effective"] is not True or any(
            record[k] != v for k, v in step.items()
        ):
            raise ValueError("inconsistent operation evidence")
    for region in spec["regions"]:
        evidence = checks["region:" + region["id"]]
        if (
            evidence["expected"] != region["expect"]
            or evidence["violation_mm3"] != 0
            or not evidence["fixture_mm3"] > 0
        ):
            raise ValueError("inconsistent gauge evidence")
    validate_comparison(
        row["crosscheck"], {**case, "steps": finishing.tools(row["trace"])}, facts
    )
    path = root / case["id"] / "part.step"
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing STEP")
    step = stable_step(path.read_bytes())
    if row["step_sha256"] != sha256(step).hexdigest():
        raise ValueError("STEP evidence mismatch")
    return step


def evaluate(
    program,
    grid,
    spec,
    root,
    *,
    public=None,
    revision_id=None,
    origin_id=None,
    challenge_edits=False,
    progress=None,
    reviewed_geometry=None,
    variant_review_id=None,
    repair_check=None,
):
    # Existing direct callers supply only a nominal digest. Sampled reviews
    # are keyed by assignment, not by public-axis or review order.
    if isinstance(reviewed_geometry, str):
        reviewed_geometry = {key(grid[0]): reviewed_geometry}
    if reviewed_geometry is not None and (
        key(grid[0]) not in reviewed_geometry
        or not reviewed_geometry.keys() <= set(map(key, grid))
    ):
        return {"status": "unverified", "checked": 0, "stage": "review_replay"}
    seen = set()
    manifest = []
    settings = []
    selection = None
    stage_ids = []
    shell_ids = []
    for i, values in enumerate(grid):
        case = {
            "id": f"check-{i}",
            "steps": lower(program, values, require_all=True)[0],
            "values": values,
            **_case_spec(spec, values),
        }
        row = attempt(case, root, 30)
        if not isinstance(row, dict) or row.get("status") != "pass":
            return {
                "status": "rejected"
                if isinstance(row, dict) and row.get("status") == "fail"
                else "unverified",
                "checked": i + 1,
            }
        try:
            step = _confirmed(case, row, root)
            current = explore.selection(case, row)
            if not i:
                selection = current
            elif not explore.consistent(selection, current):
                return {
                    "status": "unverified",
                    "checked": i + 1,
                    "selection_changed": True,
                }
            if shell.active(case["steps"]):
                shell_ids.append(key(row["checks"]["shell_geometry"]))
            if "stages" in row["checks"].get("edge_finish", {}):
                stage_ids.append(key(row["checks"]["edge_finish"]["stages"]))
            signature = measurement_key(row["facts"])
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, OSError):
            return {"status": "unverified", "checked": i + 1}
        if repair_check is not None:
            try:
                verdict = repair_check(i, values, step)
            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                ArithmeticError,
                OSError,
                subprocess.SubprocessError,
            ):
                verdict = "unverified"
            if verdict != "pass":
                return {
                    "status": "rejected" if verdict == "fail" else "unverified",
                    "stage": "repair_scope",
                    "checked": i + 1,
                }
        if (
            reviewed_geometry is not None
            and key(values) in reviewed_geometry
            and row["step_sha256"] != reviewed_geometry[key(values)]
        ):
            return {"status": "unverified", "checked": i + 1, "stage": "review_replay"}
        if not i:
            nominal, first = step, case
            if progress is not None:
                progress["nominal"] = True
        settings.append(setting(values, row["facts"]))
        manifest.append(
            {
                "values": values,
                "case_id": row["case_id"],
                "step_sha256": row["step_sha256"],
                "report_id": key(row),
            }
        )
        if signature in seen:
            return {"status": "indistinguishable_edits", "checked": i + 1}
        seen.add(signature)
    if progress is not None and "billet_milling" in spec:
        progress["milling"] = True
    extra = {}
    if variant_review_id is not None:
        extra["variant_review_id"] = variant_review_id
    if repair_check is not None:
        try:
            extra["repair_audit_id"] = critic.audit_id(root, manifest)
        except (KeyError, TypeError, ValueError, OSError):
            return {
                "status": "unverified",
                "checked": len(grid),
                "stage": "repair_scope",
            }
    if origin_id is not None or challenge_edits:
        from .invention import challenge

        try:
            trials = challenge(program, spec, manifest, root)
        except (
            ValueError,
            KeyError,
            TypeError,
            ArithmeticError,
            OSError,
            subprocess.SubprocessError,
        ):
            return {
                "status": "unverified",
                "checked": len(grid),
                "stage": "parameter_challenge",
            }
        if not all(t["detected"] for t in trials):
            return {"status": "insensitive_gauges", "checked": len(grid)}
        extra["parameter_challenges_id"] = key(trials)
        if origin_id is not None:
            extra["origin_id"] = origin_id
    if progress is not None:
        progress["grid"] = True
    comparisons = []
    if "edit_scopes" in spec:
        try:
            comparisons = edits.check_grid(spec["edit_scopes"], manifest, root)
            write(root / "edit-checks.json", comparisons)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            return {"status": "unverified", "checked": len(grid)}
        if not comparisons or any(r["status"] == "unverified" for r in comparisons):
            return {"status": "unverified", "checked": len(grid)}
        if any(r["status"] != "pass" for r in comparisons):
            return {"status": "rejected", "checked": len(grid)}
        if progress is not None:
            progress["interfaces"] = True
    replay = {**first, "id": "nominal-replay"}
    row = attempt(replay, root, 30)
    try:
        if (
            row["status"] != "pass"
            or _confirmed(replay, row, root) != nominal
            or key(row) != manifest[0]["report_id"]
        ):
            raise ValueError("non-reproducible nominal")
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, OSError):
        return {"status": "unverified", "checked": len(grid), "nominal_replayed": False}
    if public is None:
        public = {
            "brief": None,
            "bounds": spec["bounds"],
            "parameters": {
                k: list(dict.fromkeys(row[k] for row in grid)) for k in grid[0]
            },
        }
    try:
        released, companion = session_history(nominal, program, settings, row, public)
        released_history = loads(companion)["history"]
        if shell_ids and shell_ids != [
            key(item["verification"])
            for item in released_history["construction_graph"][1]["shells"]
        ]:
            raise ValueError("shell replay differs from original setting")
        if stage_ids:
            nodes = [
                node
                for node in released_history["construction_graph"]
                if "finishes" in node
            ]
            if stage_ids != [
                key([node["finishes"][i]["verification"] for node in nodes])
                for i in range(len(grid))
            ]:
                raise ValueError("finish replay differs from original setting")
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        subprocess.SubprocessError,
    ):
        return {"status": "unverified", "checked": len(grid), "history_verified": False}
    evidence = {
        "schema": "data-gen/session-evidence/1",
        **extra,
        "revision_id": revision_id,
        "edit_checks_id": key(comparisons) if comparisons else None,
        "released_step_sha256": sha256(released).hexdigest(),
        "sidecar_sha256": sha256(companion).hexdigest(),
        "program_id": key(program),
        "grid": manifest,
        "nominal_replayed": True,
        "manufacturing_qualified": False,
    }
    write(root / "evidence.json", evidence)
    with (root / "model.step.json").open("xb") as stream:
        stream.write(companion)
    with (root / "model.step").open("xb") as stream:
        stream.write(released)
    return {
        "status": "passed_checks",
        **(
            {"repair_audit_id": extra["repair_audit_id"]}
            if repair_check is not None
            else {}
        ),
        "checked": len(grid),
        "step_sha256": evidence["released_step_sha256"],
        "history_verified": True,
        "design_id": released_history["design_id"],
        "evidence_id": key(evidence),
        "nominal_replayed": True,
        "manufacturing_qualified": False,
    }


def run(
    task,
    root,
    propose,
    identity,
    turns=10,
    *,
    origin=None,
    candidate=None,
    reviewer=None,
):
    task = deepcopy(task)
    grid, spec = validate(task)
    record, program = draft(
        task["public"],
        root,
        propose,
        identity,
        turns,
        task=task,
        origin=origin,
        candidate=candidate,
        reviewer=reviewer,
    )
    if program is None:
        return record
    return adjudicate(task, root, record, program, grid, spec)


def draft(
    public,
    root,
    propose,
    identity,
    turns,
    *,
    task=None,
    origin=None,
    candidate=None,
    reviewer=None,
    review_variants=False,
):
    """Public authoring only. Blind runs supply no task until all drafts close."""
    validate_public(public)
    if review_variants and reviewer is None:
        raise ValueError("missing variant reviewer")
    if not 2 <= turns <= 24 or not identity.strip():
        raise ValueError("invalid session")
    root.mkdir(mode=0o700)
    record = {
        "language": VERSION,
        "initial_program_empty": True,
        "novelty_established": False,
        "declared_author": identity,
        "budget": turns,
        "turns": 0,
        "status": "incomplete",
        "qualified_parent": False,
    }
    if task is not None:
        write(root / "task.json", task)
        record["evaluation_id"] = key(task)
    if origin is not None:
        if origin["task_id"] != key(task):
            raise ValueError("changed generated task")
        write(root / "origin.json", origin)
        record.update(
            origin_id=key(origin),
            planning_calls=2 if candidate is None else 0,
            total_call_limit=origin["total_call_limit"],
        )

    instructions = TOOLS
    visual = getattr(propose, "visual_feedback", False) is True
    require_sample = getattr(propose, "require_visual_sample", False) is True
    if visual:
        record["visual_evidence"] = {"status": "not_inspected"}
        instructions += (
            " Add camera:{} to build, inspect or edit to receive feedback.viewport.png_hex "
            "(PNG bytes in hex, see panel_order). Prefer preset:full for six sides and eight diagonals. "
            "Modes: studio, left, right, above, below, normals, faces, depth. Check warnings and coverage; sampled does not prove correctness. "
            "Request extended:true for inner shells, a thin-material screen and nearby small features. These are advisory. "
            "On one direction, mode:compare shows four lighting directions, normals and depth together. "
            "Compare cad_normals:true against raw shading on curves. "
            "For one view optionally use detail:true or cutaway:true (remove surfaces nearer than focus). Example: "
            'camera:{"direction":[1,-1,1],"focus_mm":[10,5,2],"zoom":3}. '
            "Review proportions and unexpected features, then confirm with measurements before editing. "
            "Small topology findings are advisory, not defects. Reserve one call for submit."
        )
    if require_sample:
        instructions += " Submit only after a sampled nominal overview on this revision. Unavailable or incomplete views block submission."
    if reviewer is not None:
        if candidate is not None or origin is not None or task is None:
            raise ValueError("review requires a single supplied task")
        record["reviews"] = []
        if review_variants:
            record["review_variants"] = True
        if getattr(reviewer, "repair_scope", None) is not None:
            record["repair_scope"] = reviewer.repair_scope.rule
        instructions += (
            " Submission triggers independent nominal image review. Reserve turns to repair or restore and resubmit. "
            "feedback.review is an advisory visual suspicion; verify before editing. Pixels are panel-local x,y. "
            "Change the design before resubmitting. Three reviews maximum."
        )
    if candidate is not None:
        index, count = candidate
        record["candidate_index"] = index
        instructions += f" Independently consider {count} feasible architectures, ordered from most direct to most unconventional. Pursue alternative {index + 1}. Vary the organization of material and interfaces, not just dimensions or feature names. Return only the action, not the alternatives."

    def save(**updates):
        record.update(updates)
        write(root / "result.json", record)
        return record

    save()
    program = []
    feedback = {}
    revisions = {}
    portfolio = explore.Portfolio()
    timeline = []
    active = None
    history = []
    for turn in range(1, turns + 1):
        folder = root / f"turn-{turn}"
        folder.mkdir()
        request = {
            "instructions": instructions,
            "brief": public["brief"],
            "parameters": public["parameters"],
            "spec": {"bounds": public["bounds"]},
            "previous": program,
            "feedback": {
                **feedback,
                "history": history[-6:],
                "restorable_turns": list(revisions),
                "calls_remaining": turns - turn + 1,
            },
        }
        if portfolio.saved:
            request["feedback"]["promotable"] = portfolio.available()
        privacy.check_request("author", request)
        write(folder / "request.json", request)
        save(turns=turn)
        try:
            action = propose(deepcopy(request))
            write(folder / "action.json", action)
            if action == {"tool": "submit"} and program:
                evidence = record.get("visual_evidence", {})
                if require_sample and not (
                    evidence.get("status") == "sampled"
                    and evidence.get("revision") == active
                    and evidence.get("program_id") == key(program)
                    and evidence.get("overview")
                    and evidence.get("values")
                    == {k: v[0] for k, v in public["parameters"].items()}
                ):
                    return save(status="visual_sample_required"), None
                if reviewer is not None:
                    rounds = record["reviews"]
                    if len(rounds) >= critic.ROUNDS or any(
                        r["program_id"] == key(program) for r in rounds
                    ):
                        return save(status="review_blocked"), None
                    review = {
                        "turn": turn,
                        "revision": active,
                        "program_id": key(program),
                        "adapter_sha256": reviewer.digest,
                    }
                    rounds.append(review)
                    finding = critic.review_round(
                        public,
                        folder,
                        reviewer,
                        review,
                        lambda target, values, program=program: measure(
                            program, public["bounds"], values, [], target
                        ),
                        rounds[:-1],
                        variants=review_variants,
                    )
                    write(folder / "review.json", review)
                    save()
                    if finding is not None:
                        feedback = {"status": "suspected", "review": finding}
                        write(folder / "observation.json", feedback)
                        if turn == turns or len(rounds) == critic.ROUNDS:
                            return save(status="review_blocked"), None
                        continue
                    if review["status"] != "no_issue_observed":
                        return save(status="review_unverified"), None
                break
            base = program
            restored = None
            lineage = {}
            if isinstance(action, dict) and action.get("tool") == "restore":
                fields(action, ["tool", "turn"], _QUERIES)
                if type(action["turn"]) is not int:
                    raise ValueError("invalid revision")
                base = revisions[action["turn"]]
                restored = action["turn"]
                action = {k: v for k, v in action.items() if k != "turn"}
                action["tool"] = "inspect"
            if action["tool"] == "explore":
                fields(
                    action,
                    ["tool", "programs", "regions"],
                    set(_QUERIES)
                    - {
                        "values",
                        "faces",
                        "edges",
                        "arcs",
                        "sections",
                    },
                )
                feedback = portfolio.compare(
                    action,
                    program,
                    public,
                    folder,
                    turn,
                    active,
                    _exploration_contract,
                    _confirmed,
                )
            elif action["tool"] == "promote":
                fields(action, ["tool", "turn", "index"])
                parent, chosen, feedback = portfolio.promote(action, folder, _confirmed)
                if feedback["status"] == "pass":
                    lineage = {
                        "parent_turn": parent,
                        "from_turn": active,
                        "exploration_turn": action["turn"],
                        "candidate_index": action["index"],
                    }
                    program = chosen
            else:
                if (
                    visual
                    and "camera" in action
                    and action["tool"] in ("build", "inspect", "edit")
                ):
                    from . import viewport

                    options = viewport.camera(action["camera"])
                    program, feedback = act(
                        {k: v for k, v in action.items() if k != "camera"},
                        base,
                        public,
                        folder,
                    )
                    try:
                        report, image = viewport.inspect(
                            folder / "preview/part.step", options
                        )
                    except (ValueError, OSError):
                        feedback["viewport"] = {"status": "unavailable"}
                    else:
                        write(folder / "view.json", report)
                        (folder / "view.png").write_bytes(image)
                        feedback["viewport"] = {
                            k: v for k, v in report.items() if not k.endswith("_sha256")
                        }
                        feedback["viewport"]["png_hex"] = image.hex()
                else:
                    program, feedback = act(action, base, public, folder)
            if restored is not None:
                timeline.append(
                    {
                        "turn": turn,
                        "action": "restore",
                        "from_turn": active,
                        "target_turn": restored,
                        "program_id": key(program),
                    }
                )
                active = restored
            if (
                lineage
                or action["tool"] in ("build", "edit")
                or (
                    action["tool"] in ("repair", "fit", "redesign")
                    and feedback["selected"]
                )
            ):
                revisions[turn] = program
                timeline.append(
                    {
                        "turn": turn,
                        "action": action["tool"],
                        "parent_turn": active,
                        **lineage,
                        "program_id": key(program),
                        "program": program,
                        "selected": feedback.get("selected"),
                        "values": feedback.get("values", {}),
                        "preview_status": feedback["status"],
                    }
                )
                active = turn
            if visual:
                if "viewport" in feedback:
                    evidence = {
                        "turn": turn,
                        "revision": active,
                        "program_id": key(program),
                        "values": feedback.get("values", {}),
                        "status": feedback["viewport"]["status"],
                    }
                    if evidence["status"] != "unavailable":
                        evidence.update(
                            step_sha256=report["step_sha256"],
                            png_sha256=report["png_sha256"],
                            overview="direction" not in options,
                        )
                    record["visual_evidence"] = evidence
                elif restored is not None or active == turn:
                    record["visual_evidence"] = {
                        "status": "reinspection_required",
                        "revision": active,
                    }
        except FeatureError as exc:
            feedback = {
                "invalid_action": True,
                "source_index": exc.index,
                "code": exc.code,
                **exc.details,
            }
        except (OSError, subprocess.SubprocessError) as exc:
            return save(status="adapter_error", error=type(exc).__name__), None
        except (
            ValueError,
            KeyError,
            TypeError,
            OverflowError,
            RecursionError,
            privacy.Halt,
        ):
            feedback = {"invalid_action": True}
        write(folder / "observation.json", feedback)
        write(
            root / "revisions.json",
            {
                "schema": "data-gen/revisions/1",
                "active_turn": active,
                "events": timeline,
            },
        )
        history.append(
            {
                "turn": turn,
                "status": feedback.get("status", "invalid"),
                "values": feedback.get("values", {}),
                "volume_mm3": (feedback.get("facts") or {}).get("volume_mm3"),
                **(
                    {"frontier": feedback["frontier"]} if "frontier" in feedback else {}
                ),
                **(
                    {"batch_statuses": [r["status"] for r in feedback["results"]]}
                    if "results" in feedback
                    else {}
                ),
                "failed": [
                    k
                    for k, v in (feedback.get("checks") or {}).items()
                    if v.get("status") != "pass"
                ][:6],
            }
        )
    else:
        return save(status="exhausted"), None
    return save(status="submitted", program_id=key(program)), program


def adjudicate(
    task, root, record, program, grid, spec, *, progress=None, challenge_edits=False
):
    if record["status"] != "submitted" or key(program) != record["program_id"]:
        raise ValueError("changed submission")
    reviewed_geometry = None
    repair_check = None
    if "reviews" in record:
        try:
            reviewed_geometry = critic.confirmed(root, record, program, task["public"])
            if "repair_scope" in record and len(record["reviews"]) > 1:
                repair_check = critic.RepairScope(record["repair_scope"]).bind(
                    root, record["reviews"][0], task["public"]
                )
        except (ValueError, KeyError, TypeError, IndexError, OSError):
            record.update(status="review_unverified")
            write(root / "result.json", record)
            return record
    if "evaluation_id" not in record:
        write(root / "task.json", task)
        record["evaluation_id"] = key(task)
    public = task["public"]
    write(root / "submission.json", {"language": VERSION, "program": program, **public})
    try:
        result = evaluate(
            program,
            grid,
            spec,
            root,
            public=public,
            revision_id=key(loads((root / "revisions.json").read_bytes())),
            origin_id=record.get("origin_id"),
            challenge_edits=challenge_edits,
            progress=progress,
            reviewed_geometry=reviewed_geometry,
            variant_review_id=key(record["reviews"])
            if record.get("review_variants")
            else None,
            repair_check=repair_check,
        )
    except (ValueError, TypeError, OverflowError):
        result = {"status": "invalid_submission"}
    record.update(result)
    write(root / "result.json", record)
    return record


def starts(task, root, propose, identity, turns, *, candidates=1, origin=None):
    if type(candidates) is int and candidates == 1:
        return run(task, root, propose, identity, turns, origin=origin)
    from .competition import compete

    return compete(task, root, propose, identity, turns, candidates, origin)


def dispatch(args, caller):
    probe = args.command == "cad-probe"
    path = caller / (args.request if probe else args.task)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("invalid input")
    from_goal = not probe and args.from_goal
    data = (
        path.read_text(encoding="utf-8").strip()
        if from_goal
        else loads(path.read_bytes())
    )
    if probe:
        fields(data, ["program", "bounds"], _QUERIES)
        with TemporaryDirectory() as tmp:
            result = measure(
                data["program"],
                data["bounds"],
                data.get("values", {}),
                data.get("regions", []),
                Path(tmp),
                **{
                    k: data[k]
                    for k in _QUERIES
                    if k in data and k not in ("values", "regions")
                },
            )
            if args.sheet is not None:
                image = (Path(tmp) / "sections.png").read_bytes()
                with (caller / args.sheet).open("xb") as target:
                    target.write(image)
                for panel in result["sections"].values():
                    del panel["mask"]
            return result
    focus = None
    if args.billet_milling and not from_goal:
        raise ValueError(
            "external tasks specify billet_milling in private requirements"
        )
    if args.explore_from is not None:
        if not from_goal:
            raise ValueError("exploration is only allowed for new goals")
        from . import corpus

        focus = corpus.focus(caller / args.explore_from, data)
    if args.command == "cad-openai":
        from ..live import pilot

        return pilot(
            data,
            caller / args.directory,
            args.turns,
            args.approve_cents,
            args.send_public_design,
            send_sections=args.send_sections,
            from_goal=from_goal,
            candidates=args.candidates,
            focus=focus,
            billet_milling=args.billet_milling,
        )
    argv = args.adapter_argv
    if not argv or any(
        Path(a).is_absolute() and Path(a).is_file() and path.samefile(a) for a in argv
    ):
        raise ValueError("invalid adapter mounts")
    for tree in ("/usr", sys.prefix, sys.base_prefix):
        if path.resolve().is_relative_to(Path(tree).resolve()):
            raise ValueError("task inside shared runtime")
    directory = caller / args.directory
    if any(
        directory.resolve().is_relative_to(Path(tree).resolve())
        for tree in ("/usr", sys.prefix, sys.base_prefix)
    ):
        raise ValueError("session inside shared runtime")

    def offline(req):
        return author.adapter(argv, req, 120)

    offline.require_visual_sample = args.require_visual_sample
    offline.visual_feedback = (
        args.visual_feedback or args.require_visual_sample or args.reviewer is not None
    )
    if offline.visual_feedback and (from_goal or args.candidates != 1):
        raise ValueError("visual feedback requires one offline task")
    scope = None
    if args.repair_scope is not None:
        policy = caller / args.repair_scope
        if (
            args.reviewer is None
            or policy.is_symlink()
            or not policy.is_file()
            or policy.stat().st_size > 65536
            or policy.samefile(path)
            or policy.samefile(args.reviewer)
            or any(
                Path(a).is_absolute() and Path(a).is_file() and policy.samefile(a)
                for a in argv
            )
            or any(
                policy.resolve().is_relative_to(Path(tree).resolve())
                for tree in ("/usr", sys.prefix, sys.base_prefix)
            )
        ):
            raise ValueError("invalid private repair scope")
        scope = critic.RepairScope(loads(policy.read_bytes()))
    if args.reviewer is not None:
        return run(
            data,
            directory,
            offline,
            args.author,
            args.turns,
            reviewer=critic.Reviewer(args.reviewer, path, argv, repair_scope=scope),
        )
    if from_goal:
        from .invention import generate

        return generate(
            data,
            directory,
            lambda stage, req: author.adapter(argv, {"stage": stage, **req}, 120),
            args.author,
            args.turns,
            candidates=args.candidates,
            focus=focus,
            billet_milling=args.billet_milling,
        )
    return starts(
        data,
        directory,
        offline,
        args.author,
        args.turns,
        candidates=args.candidates,
    )
