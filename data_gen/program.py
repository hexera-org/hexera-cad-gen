"""A small, bounded JSON construction language. No eval, paths or Python callbacks."""

import math
import re

import gmsh

from . import bezier, loft, sketch, skin, sweep


def identifier(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", name):
        raise ValueError(f"invalid identifier: {name!r}")
    return name


def number(value):
    if type(value) not in (int, float) or not -10000 <= value <= 10000:
        raise ValueError(f"expected a finite number in [-10000,10000], got {value!r}")
    return value


def resolve(shape, parameters):
    """Return a literal primitive, resolving only exact parameter names."""
    if not isinstance(shape, list) or not shape:
        raise ValueError("expected a primitive array")
    kind = shape[0]
    arity = {"box": 6, "x": 5, "y": 5, "z": 5, "ring_x": 6, "ring_y": 6, "ring_z": 6}
    arity.update(cylinder=7, frustum=8, rotbox=7, sphere=4, torus=5, prism=7)
    if kind == "sweep" and len(shape) <= 9 + 4 * sweep.MAX_BENDS:
        arity[kind] = len(shape) - 1
    if kind in loft.KINDS and len(shape) <= (
        skin.MAX_ITEMS if kind == "skin" else sketch.ARC_ITEMS
    ):
        arity[kind] = len(shape) - 1
    if kind in ("profile", "revolve") and 12 <= len(shape) <= sketch.MAX_ITEMS:
        arity[kind] = len(shape) - 1
    if kind == "profile3d" and 18 <= len(shape) <= sketch.PLANE_ITEMS:
        arity[kind] = len(shape) - 1
    if (
        kind in (*sketch.CURVED, *bezier.KINDS)
        and len(shape) <= sketch.ARC_ITEMS
        and len(shape) >= sketch.header(shape) + 10
    ):
        arity[kind] = len(shape) - 1
    if not isinstance(kind, str) or kind not in arity or len(shape) - 1 != arity[kind]:
        raise ValueError(f"unknown primitive or wrong arity: {shape}")
    coords = []
    for v in shape[1:]:
        if isinstance(v, str) and v.startswith("$"):
            if v[1:] not in parameters:
                raise ValueError(f"undeclared parameter {v}")
            v = parameters[v[1:]]
        coords.append(number(v))
    if kind == "sweep":
        sweep.route([kind, *coords])
    elif kind in loft.KINDS:
        loft.parse([kind, *coords])
    elif kind in sketch.KINDS:
        sketch.validate([kind, *coords])
    elif kind in ("cylinder", "frustum"):
        if not 0.001 <= math.hypot(*coords[3:6]) <= 10000:
            raise ValueError("invalid tool axis length")
        if min(coords[6:]) < 0.001:
            raise ValueError("invalid tool radius")
        if kind == "frustum" and abs(coords[6] - coords[7]) < 0.001:
            raise ValueError("use cylinder for equal radii")
    elif kind == "prism":
        radius, height, sides, angle = coords[3:]
        if (
            min(radius, height) < 0.001
            or type(sides) is not int
            or not 3 <= sides <= 16
            or abs(angle) > 180
        ):
            raise ValueError("invalid regular polygon extrusion")
    elif kind == "rotbox":
        if min(coords[3:6]) < 0.001 or abs(coords[6]) > 180:
            raise ValueError("invalid rotated box dimensions or angle")
    elif min(coords[3:]) < 0.001:
        raise ValueError("dimensions must be at least 0.001 mm")
    if kind.startswith("ring_") and coords[-2] >= coords[-1]:
        raise ValueError("ring needs inner radius < outer radius")
    if kind == "torus" and coords[-2] - coords[-1] < 0.001:
        raise ValueError("expected a regular torus, not a horn or spindle")
    return [kind, *coords]


def primitive(shape):
    """Create one independent OCC tool or fixture from a resolved shape."""
    occ = gmsh.model.occ
    kind, x, y, z, *dims = shape
    if kind == "sweep":
        return sweep.build(shape)
    if kind in loft.KINDS:
        return loft.build(shape)
    if kind in bezier.KINDS:
        return bezier.build(shape)
    if kind in ("profile", "profile3d", *sketch.CURVED):
        return sketch.extrude(shape)
    if kind == "revolve":
        return sketch.revolve(shape)
    if kind == "box":
        return [(3, occ.addBox(x, y, z, *dims))]
    if kind == "sphere":
        return [(3, occ.addSphere(x, y, z, *dims))]
    if kind == "torus":
        return [(3, occ.addTorus(x, y, z, *dims))]
    if kind == "prism":
        radius, height, n, degrees = dims
        angles = [math.radians(degrees) + math.tau * i / n for i in range(n)]
        vertices = [
            occ.addPoint(x + radius * math.cos(a), y + radius * math.sin(a), z)
            for a in angles
        ]
        loop = occ.addCurveLoop(
            [occ.addLine(vertices[i - 1], vertices[i]) for i in range(n)]
        )
        face = occ.addPlaneSurface([loop])
        (body,) = [e for e in occ.extrude([(2, face)], 0, 0, height) if e[0] == 3]
        return [body]
    if kind == "rotbox":
        # The reference point is the centre of the bottom face, not its corner.
        w, h, d, angle = dims
        box = [(3, occ.addBox(x - w / 2, y - h / 2, z, w, h, d))]
        occ.rotate(box, x, y, z, 0, 0, 1, math.radians(angle))
        return box
    if kind == "cylinder":
        return [(3, occ.addCylinder(x, y, z, *dims))]
    if kind == "frustum":
        return [(3, occ.addCone(x, y, z, *dims))]
    direction = [0, 0, 0]
    direction["xyz".index(kind[-1])] = dims[0]
    outer = [(3, occ.addCylinder(x, y, z, *direction, dims[-1]))]
    if kind.startswith("ring_"):
        inner = [(3, occ.addCylinder(x, y, z, *direction, dims[1]))]
        outer, _ = occ.cut(outer, inner)
    return outer


def compile_steps(program, parameters):
    if not isinstance(program, list) or not 1 <= len(program) <= 64:
        raise ValueError("expected 1..64 operations")
    seen = set()
    steps = []
    for step in program:
        if not isinstance(step, dict) or set(step) != {"id", "op", "shape"}:
            raise ValueError("each step needs only id, op and shape")
        name = identifier(step["id"])
        if name in seen:
            raise ValueError(f"duplicate step {name}")
        if step["op"] == "shell" and len(steps) == 1:
            from .cad import shell

            shape = step["shape"]
            if (
                isinstance(shape, list)
                and len(shape) > 1
                and isinstance(shape[1], str)
                and shape[1].startswith("$")
            ):
                shape = [shape[0], parameters.get(shape[1][1:]), *shape[2:]]
            shell.plan(steps[0]["shape"], shape)
            steps.append({**step, "shape": shape})
            seen.add(name)
            continue
        if step["op"] not in (("add", "cut") if seen else ("add",)):
            raise ValueError("start with add; later operations must add or cut")
        seen.add(name)
        steps.append({**step, "shape": resolve(step["shape"], parameters)})
    return steps


def volume(entities):
    return math.fsum(gmsh.model.occ.getMass(d, t) for d, t in entities if d == 3)


def build(steps, history, *, export_prefixes=None):
    """Record every prefix, including redundant or destructive booleans."""
    from .cad import finishing, shell

    occ = gmsh.model.occ
    bodies = []
    previous = 0.0
    sequence = sum(step["op"] in finishing.OPS for step in steps) > 1
    for step in steps:
        selected = {}
        if step["op"] == "shell":
            bodies, selected["shell"] = shell.apply(
                bodies, steps[0]["shape"], step["shape"]
            )
            if export_prefixes is not None and len(steps) > 2:
                occ.synchronize()
                gmsh.write(str(shell.prefix_path(export_prefixes)))
        elif step["op"] in finishing.OPS:
            bodies, rails = finishing.apply(bodies, step, track_peers=sequence)
            selected["selected_edges"] = rails
            if export_prefixes is not None and len(history) + 1 < len(steps):
                occ.synchronize()
                gmsh.write(str(finishing.prefix_path(export_prefixes, len(history))))
        else:
            if not history and shell.active(steps) and step["shape"][0] == "loft":
                tool = shell.planar_stock(step["shape"])
            else:
                tool = primitive(step["shape"])
            if step["shape"][0] == "sweep":
                selected["sweep"] = sweep.properties(step["shape"])
            if step["shape"][0] in loft.KINDS:
                selected["loft"] = loft.properties(step["shape"])
            if step["shape"][0] in bezier.KINDS:
                selected["bezier"] = bezier.properties(step["shape"])
            if not bodies:
                bodies = tool
            else:
                operation = occ.fuse if step["op"] == "add" else occ.cut
                bodies, _ = operation(bodies, tool)
        current = volume(bodies)
        if not math.isfinite(current):
            raise ValueError("non-finite operation volume")
        delta = current - previous
        history.append(
            {
                **step,
                **selected,
                "solids": len(bodies),
                "volume_mm3": current,
                "delta_mm3": delta,
                "effective": (
                    delta if step["op"] in ("add", "inner_fillet") else -delta
                )
                > 1e-8,
            }
        )
        if not bodies or current <= 0:
            raise ValueError(f"{step['id']} removed the entire solid")
        previous = current
    occ.synchronize()
