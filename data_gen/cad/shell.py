"""Inward shells with source-relative face roles and analytical cavity tools."""

import math

import numpy as np

from .. import loft, sweep
from ..strict import key


class ShellError(ValueError):
    """Fixed public diagnostic, never raw CAD error text."""


def active(steps):
    return len(steps) > 1 and steps[1]["op"] == "shell"


def _plane(center, normal, area):
    return {
        "kind": "Plane",
        "normal": normal.tolist(),
        "centroid_mm": center.tolist(),
        "area_mm2": float(area),
        "loops": 1,
    }


def _polygon(points, normal):
    origin = points[0]
    q = points - origin
    weights = np.cross(q[:-1], q[1:]) @ normal / 2
    area = weights.sum()
    center = origin + weights @ (q[:-1] + q[1:]) / (3 * area)
    return _plane(center, normal, abs(area))


def _sections(shape):
    """Canonicalize convex stock into two parallel CCW loops."""
    kind = shape[0]
    if kind == "loft":
        item = loft.parse(shape)
        if len(item.sections) != 2:
            raise ShellError("shell_requires_two_loft_sections")
        return item
    frame = [0, 0, 1, 1, 0, 0]
    if kind in ("profile", "profile3d"):
        index = 11 if kind == "profile3d" else 5
        n = shape[index]
        if len(shape) != index + 1 + 2 * n:
            raise ShellError("shell_requires_single_loop")
        if index == 11:
            frame = shape[5:11]
        height = shape[4]
        xy = shape[index + 1 :]
    elif kind == "prism":
        radius, height, n, angle = shape[4:]
        if type(n) is not int or not 3 <= n <= 12:
            raise ShellError("shell_requires_3_to_12_sides")
        xy = []
        for i in range(n):
            a = math.radians(angle) + math.tau * i / n
            xy.extend([radius * math.cos(a), radius * math.sin(a)])
    elif kind in ("box", "rotbox"):
        w, d, height = shape[4:7]
        n = 4
        x = y = 0
        if kind == "rotbox":
            a = math.radians(shape[7])
            frame[3:] = [math.cos(a), math.sin(a), 0]
            x, y = -w / 2, -d / 2
        xy = [x, y, x + w, y, x + w, y + d, x, y + d]
    else:
        raise ShellError("unsupported_shell_stock")
    return loft.parse(["loft", *shape[1:4], *frame, n, 0, *xy, height, *xy])


def _polygon_faces(item):
    a, b = item.world
    z = item.frame[2]
    faces = [_polygon(a, -z), _polygon(b, z)]
    for i, p in enumerate(a):
        j = (i + 1) % len(a)
        normal = np.cross(a[j] - p, b[i] - p)
        normal /= math.hypot(*normal)
        if abs((b[j] - p) @ normal) > 1e-8:
            raise ShellError("shell_nonplanar_panel")
        faces.append(_polygon(np.array([p, a[j], b[j], b[i]]), normal))
    return faces


def _poly(shape, t, opened):
    item = _sections(shape)
    faces = _polygon_faces(item)
    n = len(faces) - 2
    if any(i >= len(faces) for i in opened):
        raise ShellError("shell_unknown_face")
    for i in opened:
        if i >= 2 and (0 in opened or 1 in opened or 2 + (i - 1) % n in opened):
            raise ShellError("shell_openings_must_not_touch")
    # Offset each supporting plane by the true normal distance. Intersect
    # the adjacent side lines on each new cap, keeping vertex identity.
    normals = np.asarray([f["normal"] for f in faces[2:]]) @ item.frame.T
    shift = np.array([0 if i + 2 in opened else t for i in range(n)])
    supports = (
        np.sum(normals[:, :2] * item.sections[0], axis=1)
        + normals[:, 2] * item.heights[0]
        - shift
    )
    low, high = item.heights + [0 if 0 in opened else t, 0 if 1 in opened else -t]
    cavity = [
        "loft",
        *item.origin.tolist(),
        *item.frame[2].tolist(),
        *item.frame[0].tolist(),
        n,
    ]
    for h in (low, high):
        limits = supports - h * normals[:, 2]
        cavity.append(float(h))
        for i in range(n):
            pair = [i - 1, i]
            matrix = normals[pair, :2]
            if abs(np.linalg.det(matrix)) < 1e-7:
                raise ShellError("shell_ill_conditioned_corner")
            p = np.linalg.solve(matrix, limits[pair])
            if np.max(normals[:, :2] @ p - limits) > 1e-8:
                raise ShellError("shell_offset_crossing")
            cavity.extend(p.tolist())
    inside = loft.parse(cavity)
    inner = _polygon_faces(inside)

    def volume(s):
        a, b = s.sections
        return float(
            (s.heights[1] - s.heights[0])
            * sum(
                w * loft._area_moment(p)[0]
                for p, w in ((a, 1), ((a + b) / 2, 4), (b, 1))
            )
            / 6
        )

    return cavity, faces, inner, volume(item), volume(inside)


def _round_faces(origin, axis, length, a, b):
    sides = math.hypot(length, b - a)
    cap0 = _plane(origin, -axis, math.pi * a * a)
    cap1 = _plane(origin + length * axis, axis, math.pi * b * b)
    side = {
        "kind": "Cylinder" if a == b else "Cone",
        "axis": axis.tolist(),
        "inward": False,
        "area_mm2": math.pi * (a + b) * sides,
        "centroid_mm": (origin + axis * length * (a + 2 * b) / (3 * (a + b))).tolist(),
        "span_rad_mm": [math.tau, sides],
    }
    if a == b:
        side["diameter_mm"] = 2 * a
    else:
        side["radii_mm"] = sorted([a, b])
        side["growth"] = (axis if b > a else -axis).tolist()
    return [cap0, cap1, side], math.pi * length * (a * a + a * b + b * b) / 3


def _round(shape, t, opened):
    if any(i > 1 for i in opened):
        raise ShellError("shell_round_caps_only")
    origin = np.array(shape[1:4], float)
    if shape[0] in ("x", "y", "z"):
        axis = np.eye(3)["xyz".index(shape[0])]
        length = shape[4]
        a = b = shape[5]
    else:
        length = math.hypot(*shape[4:7])
        axis = np.array(shape[4:7]) / length
        a, b = shape[7], shape[-1]
    slope = (b - a) / length
    low = 0 if 0 in opened else t
    high = length - (0 if 1 in opened else t)
    delta = t * math.hypot(1, slope)
    r, s = a + slope * low - delta, a + slope * high - delta
    if min(high - low, r, s) < 0.001:
        raise ShellError("shell_collapsed_core")
    start = origin + low * axis
    cavity = [
        "cylinder" if a == b else "frustum",
        *start.tolist(),
        *((high - low) * axis).tolist(),
        r,
    ]
    if a != b:
        cavity.append(s)
    outer, v = _round_faces(origin, axis, length, a, b)
    inside, w = _round_faces(start, axis, high - low, r, s)
    return cavity, outer, inside, v, w


def _routed(shape, t, opened):
    from .routes import targets

    if shape[5] or any(i > 1 for i in opened):
        raise ShellError("shell_requires_solid_sweep_and_cap_roles")
    route = sweep.route(shape)
    cavity = shape.copy()
    cavity[4] -= t
    for role, run, pos, sign in (
        (0, route[0], 1, 1),
        (1, route[-1], len(shape) - 3, -1),
    ):
        if role not in opened:
            if run.length - t < 0.001:
                raise ShellError("shell_cap_reaches_bend")
            cavity[pos : pos + 3] = (
                np.array(shape[pos : pos + 3]) + sign * t * run.tangent
            ).tolist()

    def faces(s):
        rows = targets(s)
        return rows[-2:] + rows[:-2]

    return (
        cavity,
        faces(shape),
        faces(cavity),
        sweep.properties(shape)["volume_mm3"],
        sweep.properties(cavity)["volume_mm3"],
    )


def plan(stock, selector):
    if (
        not isinstance(stock, list)
        or not 5 <= len(stock) <= 86
        or not isinstance(stock[0], str)
        or any(
            type(v) not in (int, float) or not -10000 <= v <= 10000 for v in stock[1:]
        )
    ):
        raise ShellError("invalid_shell_stock")
    if (
        not isinstance(selector, list)
        or not 2 <= len(selector) <= 8
        or selector[0] != "walls"
        or type(selector[1]) not in (int, float)
        or not 0.001 <= selector[1] <= 10000
        or any(type(i) is not int or not 0 <= i <= 13 for i in selector[2:])
        or selector[2:] != sorted(set(selector[2:]))
    ):
        raise ShellError("invalid_shell_thickness_or_roles")
    t = selector[1]
    opened = selector[2:]
    kind = stock[0]
    if kind in ("x", "y", "z", "cylinder", "frustum"):
        make = _round
    elif kind == "sweep":
        make = _routed
    else:
        make = _poly
    try:
        cavity, outer, inner, volume, removed = make(stock, t, opened)
    except (loft.LoftError, sweep.SweepError, np.linalg.LinAlgError) as exc:
        raise ShellError("invalid_shell_stock_or_offset") from exc
    if not 0 < removed < volume:
        raise ShellError("shell_collapsed_core")
    return {
        "cavity": cavity,
        "thickness_mm": t,
        "open_roles": opened,
        "volume_mm3": volume - removed,
        "removed_mm3": removed,
        "outer": outer,
        "inner": inner,
    }


def targets(data):
    result = []
    for i, (outer, inner) in enumerate(zip(data["outer"], data["inner"], strict=True)):
        if i in data["open_roles"]:
            a, b = outer["area_mm2"], inner["area_mm2"]
            if a - b < 1e-8:
                raise ShellError("shell_collapsed_rim")
            centroid = (
                a * np.array(outer["centroid_mm"]) - b * np.array(inner["centroid_mm"])
            ) / (a - b)
            result.append(
                {
                    **outer,
                    "loops": 2,
                    "area_mm2": a - b,
                    "centroid_mm": centroid.tolist(),
                }
            )
        else:
            flip = (
                {"normal": [-v for v in inner["normal"]]}
                if "normal" in inner
                else {"inward": True}
            )
            result.extend((outer, {**inner, **flip}))
    return result


def _read(face):
    import gmsh

    from . import routes

    m = gmsh.model
    row = routes._read(face)
    kind = row["kind"]
    if kind == "Cone":
        props = m.getEntityProperties(*face)[1]
        if len(props) != 8 or not np.isfinite(props).all():
            raise ShellError("invalid_shell_cone")
        axis = props[3:6]
        lo, hi = m.getParametrizationBounds(*face)
        uv = (lo + hi) / 2
        point = m.getValue(*face, uv) - props[:3]
        radial = point - axis * (axis @ point)
        row.update(
            axis=axis.tolist(),
            growth=(axis if props[7] > 0 else -axis).tolist(),
            inward=bool(m.getNormal(face[1], uv) @ radial < 0),
            radii_mm=sorted(
                float(props[6] + p[1] * math.sin(props[7])) for p in (lo, hi)
            ),
            span_rad_mm=(hi - lo).tolist(),
        )
    return row


def _match(required, *, stock=None):
    import gmsh

    from . import routes

    faces = gmsh.model.getEntities(2)
    if len(faces) != len(required):
        raise ShellError("shell_face_count_changed")
    unmatched = {f: _read(f) for f in faces}
    if stock is not None:
        # An extruded base can retain the original sketch orientation.
        # Orient stock planes by material, never change imported normals.
        for row in unmatched.values():
            if row["kind"] != "Plane":
                continue
            p = np.asarray(row["centroid_mm"])
            n = np.asarray(row["normal"])
            sides = [
                gmsh.model.isInside(*stock, p + sign * 1e-5 * n) for sign in (-1, 1)
            ]
            if sides == [0, 1]:
                row["normal"] = (-n).tolist()
            elif sides != [1, 0]:
                raise ShellError("shell_ambiguous_stock_normal")
    rows = []
    tags = []
    for target in required:
        matches = [f for f, row in unmatched.items() if routes._matches(target, row)]
        if len(matches) != 1:
            raise ShellError("shell_face_mismatch")
        face = matches[0]
        tags.append(face[1])
        rows.append(unmatched.pop(face))
    return tags, rows


def planar_stock(shape):
    """Build planar loft panels as planes, not offsets of spline supports."""
    import gmsh

    occ = gmsh.model.occ
    lower, upper = loft.parse(shape).world
    a, b = [[occ.addPoint(*p) for p in ring] for ring in (lower, upper)]
    n = len(a)

    def edges(ring):
        return [occ.addLine(p, ring[(i + 1) % n]) for i, p in enumerate(ring)]

    bottom, top = edges(a), edges(b)
    rails = [occ.addLine(p, q) for p, q in zip(a, b, strict=True)]
    loops = [[-tag for tag in reversed(bottom)], top]
    loops.extend([bottom[i], rails[(i + 1) % n], -top[i], -rails[i]] for i in range(n))
    faces = [occ.addPlaneSurface([occ.addCurveLoop(loop)]) for loop in loops]
    return [(3, occ.addVolume([occ.addSurfaceLoop(faces)]))]


def _offset(bodies, data):
    import gmsh

    occ = gmsh.model.occ
    occ.synchronize()
    tags, _ = _match(data["outer"], stock=bodies[0])
    remove = [tags[i] for i in data["open_roles"]]
    (body,) = bodies
    try:
        offset = occ.addThickSolid(body[1], remove, -data["thickness_mm"])
        if len(offset) != 1 or offset[0][0] != 3:
            raise ShellError("shell_invalid_offset")
        if remove:
            occ.remove(bodies, recursive=True)
        else:
            # With no excluded faces OCC returns the inward solid, not a wall.
            offset, _ = occ.cut(bodies, offset)
    except Exception as exc:
        raise ShellError("shell_kernel_offset_failed") from exc
    if (
        len(offset) != 1
        or offset[0][0] != 3
        or not math.isclose(occ.getMass(*offset[0]), data["volume_mm3"], rel_tol=1e-7)
    ):
        raise ShellError("shell_volume_mismatch")
    return offset


def _cut(bodies, data):
    import gmsh

    from ..program import primitive

    cavity = data["cavity"]
    # An enclosed planar cavity should retain plane supports, just like
    # the offsets on open stock. Its corner intersections are analytical.
    core = (
        planar_stock(cavity)
        if not data["open_roles"] and cavity[0] == "loft"
        else primitive(cavity)
    )
    result, _ = gmsh.model.occ.cut(bodies, core)
    return result


def _explicit(stock, data):
    return stock[0] == "sweep" or not data["open_roles"]


def apply(bodies, stock, selector):
    data = plan(stock, selector)
    # Native offsets of routed bars and sealed cores can reorder faces
    # between processes. Export the explicit core instead, and require the
    # independent kernel offset to agree in both directions during verify.
    operation = _cut if _explicit(stock, data) else _offset
    return operation(bodies, data), data


def prefix_path(path):
    return path.with_name(f"{path.stem}-shell.step")


def _artifact(path, steps):
    return path if len(steps) == 2 else prefix_path(path)


def thickness(faces, opened):
    """Normal distances between measured supports, not rim widths."""
    result = []
    index = role = 0
    while index < len(faces):
        outer = faces[index]
        index += 1
        if role not in opened:
            inner = faces[index]
            index += 1
            kind = outer["kind"]
            if kind == "Plane":
                delta = np.subtract(outer["centroid_mm"], inner["centroid_mm"])
                distance = float(delta @ outer["normal"])
            elif kind == "Cylinder":
                distance = (outer["diameter_mm"] - inner["diameter_mm"]) / 2
            elif kind == "Torus":
                distance = outer["minor_mm"] - inner["minor_mm"]
            elif kind == "Cone":
                # Recover the radius at each lateral area's centroid station,
                # then project the meridian separation onto the unit normal.
                def radial(row):
                    a, b = row["radii_mm"]
                    return a + (b - a) * (a + 2 * b) / (3 * (a + b))

                a, b = outer["radii_mm"]
                sine = (b - a) / outer["span_rad_mm"][1]
                delta = np.subtract(outer["centroid_mm"], inner["centroid_mm"])
                distance = (radial(outer) - radial(inner)) * math.sqrt(
                    1 - sine * sine
                ) - float(delta @ outer["growth"]) * sine
            else:
                raise ShellError("shell_unsupported_support")
            result.append(distance)
        role += 1
    return result


def verify(path, steps, trace):
    """Measure the actual shell STEP, then compare with stock minus core."""
    import gmsh

    from ..inspect import shape_facts
    from ..program import primitive
    from .difference import _mass
    from .finishing import _digest

    model = gmsh.model
    occ = model.occ
    previous = model.getCurrent()
    artifact = _artifact(path, steps)
    data = trace[1]["shell"]
    digest = _digest(artifact)
    model.add("shell_check")
    try:
        occ.importShapes(str(artifact), highestDimOnly=False, format="step")
        occ.synchronize()
        facts = shape_facts()
        actual = model.getEntities(3)
        _, faces = _match(targets(data))
        # Keep reference entities separate while matching stock faces.
        # The analytical construction and native offset exchange roles for
        # sweeps and sealed cores, but neither check is optional.
        occ.remove(actual, recursive=True)
        occ.synchronize()
        shape = steps[0]["shape"]
        explicit = _explicit(shape, data)
        stock = (
            planar_stock(shape) if explicit and shape[0] == "loft" else primitive(shape)
        )
        reference = (_offset if explicit else _cut)(stock, data)
        actual = occ.importShapes(str(artifact), format="step")
        if len(reference) != 1 or len(actual) != 1:
            raise ShellError("shell_reference_not_single_solid")
        volume = _mass(reference)
        if not math.isclose(volume, data["volume_mm3"], rel_tol=1e-7):
            raise ShellError("shell_reference_volume")
        excess, _ = occ.cut(occ.copy(actual), occ.copy(reference))
        missing, _ = occ.cut(reference, actual)
        return {
            "status": "pass",
            "step_sha256": digest,
            "faces": faces,
            "thicknesses_mm": thickness(faces, data["open_roles"]),
            "facts": facts,
            # OCC may integrate reference faces in a different order. Only
            # serialize this disposable reference scalar to ten significant
            # digits AFTER testing the raw volume. STEP facts and both
            # Boolean residuals retain their full precision.
            "reference_mm3": float(format(volume, ".10g")),
            "excess_mm3": _mass(excess),
            "missing_mm3": _mass(missing),
        }
    finally:
        model.remove()
        model.setCurrent(previous)


def validate(path, steps, trace, report, final):
    from .finishing import _digest

    data = plan(steps[0]["shape"], steps[1]["shape"])
    record = trace[1]
    if key(data) != key(record["shell"]) or report["step_sha256"] != _digest(
        _artifact(path, steps)
    ):
        raise ShellError("shell_evidence_mismatch")
    validate_report(data, report)
    if (
        not math.isclose(-record["delta_mm3"], data["removed_mm3"], rel_tol=1e-7)
        or not math.isclose(record["volume_mm3"], data["volume_mm3"], rel_tol=1e-7)
        or (len(steps) == 2 and key(report["facts"]) != key(final))
    ):
        raise ShellError("shell_trace_mismatch")


def validate_report(data, report):
    from . import routes

    required = targets(data)
    routes.validate(required, report)
    measured = thickness(report["faces"], data["open_roles"])
    if key(measured) != key(report["thicknesses_mm"]) or any(
        abs(t - data["thickness_mm"]) > 1e-6 for t in measured
    ):
        raise ShellError("shell_wrong_thickness")
    facts = report["facts"]
    openings = len(data["open_roles"])
    if (
        facts["solids"] != 1
        or facts["shells"] != (1 if openings else 2)
        or facts["boundary_euler"] != 4 - 2 * openings
        or facts["faces"] != len(required)
        or facts["edge_incidence_errors"]
        or facts["loose_entities"]
        or not math.isclose(
            facts["area_mm2"], math.fsum(r["area_mm2"] for r in required), rel_tol=1e-7
        )
        or any(
            not math.isclose(v, data["volume_mm3"], rel_tol=1e-7)
            for v in (
                report["reference_mm3"],
                facts["volume_mm3"],
            )
        )
        or any(
            type(report[k]) not in (int, float) or report[k] != 0
            for k in ("excess_mm3", "missing_mm3")
        )
    ):
        raise ShellError("shell_verification_mismatch")
