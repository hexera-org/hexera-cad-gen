"""Measure the artifact, never the recipe, action name, or expected verdict."""

import math
from collections import Counter

import gmsh
import numpy as np

from . import datum, taper
from .privacy import diagnostic
from .program import identifier, number, primitive, resolve, volume


def _torus_extrema(bodies, bounds):
    """Supplement slab queries with actual stationary points on trimmed tori.

    A tilted torus can protrude past both its OCC box and the distance
    witness. Use only the measured face, never a route or expected bounds.
    """
    m = gmsh.model
    for face in m.getBoundary(bodies, combined=False, oriented=False):
        if m.getType(*face) != "Torus":
            continue
        props = m.getEntityProperties(*face)[1]
        if len(props) != 8 or not np.isfinite(props).all():
            raise ValueError("invalid torus support")
        center, axis = props[:3], props[3:6]
        major, minor = props[6:]
        if not major > minor > 0 or abs(np.linalg.norm(axis) - 1) > 1e-7:
            continue
        for side in range(6):
            i = side % 3
            sign = -1 if side < 3 else 1
            direction = sign * np.eye(3)[i]
            planar = direction - axis * (axis @ direction)
            magnitude = np.linalg.norm(planar)
            if magnitude < 1e-10:
                continue  # non-isolated extremum; keep the slab result
            point = center + major * planar / magnitude + minor * direction
            if sign * (point[i] - bounds[side]) <= 1e-7:
                continue
            projected, uv = m.getClosestPoint(*face, point)
            # Trim classification by itself can project onto the opposite
            # meridian. Check XYZ as well as the actual trimmed UV domain.
            if (
                math.dist(projected, point) <= 1e-7
                and m.isInside(*face, uv, parametric=True) == 1
                and math.dist(m.getValue(*face, uv), point) <= 1e-7
            ):
                bounds[side] = float(point[i])


def support_bounds(bodies):
    """OCC boxes may bound an untrimmed tilted surface. Measure six supports."""
    m = gmsh.model
    occ = m.occ
    raw = m.getBoundingBox(-1, -1)
    span = max(hi - lo for lo, hi in zip(raw[:3], raw[3:], strict=True))
    if not math.isfinite(span) or not span > 0:
        raise ValueError("invalid bounding extent")
    result = []
    for side in range(6):
        axis = side % 3
        sign = -1 if side < 3 else 1
        corner = [v - span for v in raw[:3]]
        size = [3 * span] * 3
        plane = raw[side] + sign * span
        corner[axis] = plane - (span if sign < 0 else 0)
        size[axis] = span
        slab = occ.addBox(*corner, *size)
        try:
            distances = [occ.getDistance(*body, 3, slab)[0] for body in bodies]
            if not all(math.isfinite(d) and d > 0 for d in distances):
                raise ValueError("solid support distance unavailable")
            result.append(plane - sign * min(distances))
        finally:
            occ.remove([(3, slab)], recursive=True)
    _torus_extrema(bodies, result)
    return result


def shape_facts():
    m = gmsh.model
    bodies = m.getEntities(3)
    faces = m.getEntities(2)
    if not bodies:
        raise ValueError("no solid volume")
    # Count face uses rather than unique adjacent faces: a cylindrical seam
    # has two uses in the same face. Also reject loose faces/edges/vertices.
    boundary = m.getBoundary(bodies, combined=False)
    uses = Counter(m.getBoundary(faces, combined=False))
    edges = m.getEntities(1)
    points = set(m.getBoundary(edges, combined=False))
    # A face with k inner wires contributes 1-k, not 1. This is a boundary
    # invariant for the trimmed analytic solids supported by the DSL. Check
    # shell count separately: a cavity and a new tunnel can cancel in Euler.
    wires = [len(m.occ.getCurveLoops(tag)[0]) for _, tag in faces]
    if not wires or not all(wires):
        raise ValueError("cannot classify a face without boundary wires")
    shells = sum(len(m.occ.getSurfaceLoops(t)[0]) for _, t in bodies)
    euler = len(points) - len(edges) + sum(2 - n for n in wires)
    area = math.fsum(m.occ.getMass(*face) for face in faces)
    mass = volume(bodies)
    bounds = support_bounds(bodies)
    center = list(m.occ.getCenterOfMass(*bodies[0])) if len(bodies) == 1 else None
    inertia = (
        m.occ.getMatrixOfInertia(*bodies[0]).tolist() if len(bodies) == 1 else None
    )
    if center and not all(map(math.isfinite, [*center, *inertia])):
        raise ValueError("non-finite mass properties")
    if not all(map(math.isfinite, [area, mass, *bounds])):
        raise ValueError("non-finite geometry")
    return {
        "solids": len(bodies),
        "volume_mm3": mass,
        "center_mm": center,
        "inertia_mm5": inertia,
        "area_mm2": area,
        "bounds": bounds,
        "faces": len(faces),
        "shells": shells,
        "boundary_euler": euler,
        "edge_incidence_errors": sum(uses[e] != 2 for e in edges),
        "loose_entities": len(set(faces) - set(boundary))
        + len(set(edges) - set(uses))
        + len(set(m.getEntities(0)) - points),
    }


def import_step(path):
    gmsh.clear()
    gmsh.model.add("inspection")
    gmsh.model.occ.importShapes(str(path), highestDimOnly=False, format="step")
    gmsh.model.occ.synchronize()
    return shape_facts()


def requirements(spec, params):
    if not isinstance(spec, dict) or set(spec) - {
        "openings",
        "topology",
        "cad_only",
        "rectangular_pocket",
        "coaxial_taper",
    } != {
        "bounds",
        "regions",
    }:
        raise ValueError("spec requires bounds and regions")
    if "topology" in spec:
        topology = spec["topology"]
        if (
            not isinstance(topology, dict)
            or set(topology) != {"cavities", "handles"}
            or any(type(v) is not int or v < 0 for v in topology.values())
        ):
            raise ValueError(
                "topology requires nonnegative integer cavities and handles"
            )
    openings = spec.get("openings", {})
    if not isinstance(openings, dict) or any(
        side not in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
        or type(n) is not int
        or n < 0
        for side, n in openings.items()
    ):
        raise ValueError("openings must specify nonnegative counts on envelope sides")
    bounds = spec["bounds"]
    if (
        not isinstance(bounds, list)
        or len(bounds) != 6
        or any(number(a) >= number(b) for a, b in zip(bounds[:3], bounds[3:]))
    ):
        raise ValueError("invalid bounds")
    if "rectangular_pocket" in spec:
        datum.validate(spec["rectangular_pocket"], bounds)
    if "coaxial_taper" in spec:
        taper.validate(spec["coaxial_taper"], bounds)
    if not isinstance(spec["regions"], list) or not 1 <= len(spec["regions"]) <= 64:
        raise ValueError("expected 1..64 regions")
    probes = {}
    for r in spec["regions"]:
        if not isinstance(r, dict) or set(r) - {"except"} != {"id", "expect", "shape"}:
            raise ValueError("region needs only id, expect and shape")
        name = identifier(r["id"])
        if name in probes or r["expect"] not in ("material", "void"):
            raise ValueError(f"invalid or duplicate region {name}")
        exclusions = r.get("except", [])
        if not isinstance(exclusions, list) or len(exclusions) > 16:
            raise ValueError("expected at most 16 fixture exclusions")
        probes[name] = (
            r["expect"],
            resolve(r["shape"], params),
            [resolve(s, params) for s in exclusions],
        )
    exact = spec.get("cad_only", [])
    if (
        not isinstance(exact, list)
        or not set(exact) < set(probes)
        or len(set(exact)) != len(exact)
    ):
        raise ValueError("invalid CAD-only scope")
    return bounds, probes


def fixture_volume(shape, exclusions=(), *, void_bounds=None):
    """Only space inside the specified envelope can witness a void.

    Never clip material requirements: missing material outside the part counts.
    """
    occ = gmsh.model.occ
    fixture = primitive(shape)
    if exclusions:
        tools = [part for s in exclusions for part in primitive(s)]
        fixture, _ = occ.cut(fixture, tools)
    if void_bounds is not None and fixture:
        dims = [
            hi - lo for lo, hi in zip(void_bounds[:3], void_bounds[3:], strict=True)
        ]
        envelope = primitive(["box", *void_bounds[:3], *dims])
        fixture, _ = occ.intersect(fixture, envelope)
    capacity = volume(fixture)
    if not math.isfinite(capacity) or not capacity > 1e-9:
        raise ValueError("fixture has no measurable volume in the required domain")
    return fixture, capacity


def occupancy(body, shape, exclusions=(), *, void_bounds=None, localization=None):
    occ = gmsh.model.occ
    fixture, capacity = fixture_volume(shape, exclusions, void_bounds=void_bounds)
    # Measure the *forbidden* solid directly. A thin obstruction in a long
    # tunnel must not disappear into a relative volume tolerance. Likewise,
    # subtract stock from a material gauge rather than subtracting near-equal
    # floating-point masses. Boundary-only contact is not a solid.
    if void_bounds is not None:
        residual, _ = occ.intersect(occ.copy([body]), fixture)
    else:
        residual, _ = occ.cut(fixture, occ.copy([body]))
    try:
        masses = [occ.getMass(dim, tag) for dim, tag in residual if dim == 3]
        if any(not math.isfinite(v) or v <= 0 for v in masses):
            raise ValueError("indeterminate residual solid")
        violation = math.fsum(masses)
        if localization is not None and masses:
            solids = [part for part in residual if part[0] == 3]
            largest = solids[masses.index(max(masses))]
            localization.update(
                residual_solids=len(solids),
                largest_centroid_mm=occ.getCenterOfMass(*largest),
                largest_bounds_mm=occ.getBoundingBox(*largest),
            )
        fraction = violation / capacity
        ratio = fraction if void_bounds is not None else 1 - fraction
        if not -1e-6 <= ratio <= 1 + 1e-6:
            raise ValueError("inconsistent overlap")
        return ratio, capacity, violation
    finally:
        if residual:
            occ.remove(residual, recursive=True)


def verdict(checks):
    # A demonstrated kernel/analytical contradiction invalidates the whole
    # observation, even if a different check detected a genuine defect.
    if any(c["status"] == "unverified" and "boolean" in c for c in checks.values()):
        return "unverified"
    states = {item["status"] for item in checks.values()}
    if "fail" in states:
        return "fail"
    return "pass" if states == {"pass"} else "unverified"


def inertia_matches(before, after):
    """Compare the tensor in the declared frame, relative to the largest entry."""
    a, b = before["inertia_mm5"], after["inertia_mm5"]
    return max(abs(x - y) for x, y in zip(a, b, strict=True)) <= max(
        1e-8, max(map(abs, a)) * 1e-7
    )


def openings_on_plane(side, bounds):
    """Interior wires on one planar face; do not guess across split faces."""
    m = gmsh.model
    axis = "xyz".index(side[0])
    position = bounds[axis + (3 if side.endswith("max") else 0)]
    faces = []
    for dim, tag in m.getEntities(2):
        if m.getType(dim, tag) != "Plane":
            continue
        box = m.getBoundingBox(dim, tag)
        if max(abs(box[i] - position) for i in (axis, axis + 3)) <= 1e-4:
            faces.append(tag)
    if len(faces) != 1:
        raise ValueError(f"expected one planar support, found {len(faces)}")
    loops, _ = m.occ.getCurveLoops(faces[0])
    if len(loops) < 1:
        raise ValueError("no outer loop")
    return len(loops) - 1


def geometry_checks(facts, bounds, spec, before):
    """Pure rules shared by live inspection and evidence replay."""
    checks = {}

    def check(name, ok):
        checks[name] = {"status": "pass" if ok else "fail"}

    check(
        "single_solid",
        facts["solids"] == 1 and facts["volume_mm3"] > 0 and facts["area_mm2"] > 0,
    )
    check(
        "closed_incidence",
        facts["edge_incidence_errors"] == 0 and facts["loose_entities"] == 0,
    )
    if before is not None:
        check(
            "roundtrip",
            before["solids"] == facts["solids"]
            and (
                facts["solids"] != 1
                or (
                    bounds_close(before["center_mm"], facts["center_mm"])
                    and inertia_matches(before, facts)
                )
            )
            and before["shells"] == facts["shells"]
            and before["boundary_euler"] == facts["boundary_euler"]
            and all(
                math.isclose(before[k], facts[k], rel_tol=1e-7, abs_tol=1e-6)
                for k in ("volume_mm3", "area_mm2")
            )
            and bounds_close(before["bounds"], facts["bounds"]),
        )
    structure = verdict(checks)
    check("envelope", bounds_close(bounds, facts["bounds"]))
    if "topology" in spec:
        euler = facts["boundary_euler"]
        shells = facts["shells"]
        handles = shells - euler // 2
        if structure != "pass" or shells < 1 or euler % 2 or handles < 0:
            checks["topology"] = {
                "status": "unverified",
                "reason": "unsupported boundary topology",
            }
        else:
            actual = {"cavities": shells - 1, "handles": handles}
            check("topology", actual == spec["topology"])
            checks["topology"].update(expected=spec["topology"], actual=actual)
    return structure, checks


def legacy_region_passes(want, ratio):
    return ratio >= 1 - 1e-6 if want == "material" else ratio <= 1e-6


def inspect_step(path, spec, params, before=None, *, localize=False):
    bounds, probes = requirements(spec, params)
    facts = import_step(path)
    structure, checks = geometry_checks(facts, bounds, spec, before)
    for name, feature in (("rectangular_pocket", datum), ("coaxial_taper", taper)):
        if name not in spec:
            continue
        try:
            if structure != "pass":
                raise ValueError("structural prerequisite")
            checks[name] = feature.evaluate(spec[name], feature.measure(bounds))
        except Exception as exc:  # noqa: BLE001 - unsupported topology cannot qualify
            checks[name] = {
                "status": "unverified",
                "reason": diagnostic(exc),
            }
    for side, count in spec.get("openings", {}).items():
        name = "openings:" + side
        try:
            if structure != "pass":
                raise ValueError("structural prerequisite")
            measured = openings_on_plane(side, bounds)
        except Exception as exc:  # noqa: BLE001 - unsupported or ambiguous face
            checks[name] = {"status": "unverified", "reason": diagnostic(exc)}
        else:
            checks[name] = {
                "status": "pass" if measured == count else "fail",
                "expected": count,
                "actual": measured,
            }
    for name, (want, shape, exclusions) in probes.items():
        key = "region:" + name
        if structure != "pass":
            checks[key] = {"status": "unverified", "reason": "structural prerequisite"}
            continue
        try:
            location = {}
            ratio, capacity, violation = occupancy(
                gmsh.model.getEntities(3)[0],
                shape,
                exclusions,
                void_bounds=bounds if want == "void" else None,
                localization=location if localize else None,
            )
        except Exception as exc:  # noqa: BLE001 - an OCC failure is not an empty region
            checks[key] = {"status": "unverified", "reason": diagnostic(exc)}
            continue
        checks[key] = {"status": "pass" if violation == 0 else "fail"}
        checks[key].update(
            **location,
            occupied_fraction=ratio,
            expected=want,
            fixture_mm3=capacity,
            violation_mm3=violation,
        )
    return {
        "facts": facts,
        "structure": structure,
        "checks": checks,
        "status": verdict(checks),
    }


def bounds_close(a, b):
    return all(abs(x - y) <= 1e-4 for x, y in zip(a, b, strict=True))
