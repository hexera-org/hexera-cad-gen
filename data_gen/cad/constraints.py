"""Bounded local 2D sketch constraints. No executable inputs."""

import math

import numpy as np

from .. import arcs, bezier, sketch

TOL = 1e-9
MAX_ITERATIONS = 32
MAX_CONDITION = 10000
# Vertex references followed by scalar arguments. U and V are sketch-local.
SIGNATURES = {
    "at": (1, 2),
    "u": (1, 1),
    "v": (1, 1),
    "du": (2, 1),
    "dv": (2, 1),
    "horizontal": (2, 0),
    "vertical": (2, 0),
    "midpoint": (3, 0),
    "mirror_u": (2, 1),
    "mirror_v": (2, 1),
    "length": (2, 1),
    "equal": (4, 0),
    "perpendicular": (4, 0),
    "parallel": (4, 0),
    "tangent": (2, 3),
    "radius": (2, 1),
    "smooth": (3, 0),
}


class ConstraintError(ValueError):
    def __init__(self, code, **details):
        super().__init__(code)
        self.details = details


def _parse(rules, count, dimension):
    if not isinstance(rules, list) or not 1 <= len(rules) <= 64:
        raise ConstraintError("expected_1_to_64_constraints")
    result = []
    for index, rule in enumerate(rules):
        try:
            if not isinstance(rule, list) or not rule:
                raise ValueError
            name = rule[0]
            refs, args = SIGNATURES[name]
            ids = rule[1 : refs + 1]
            if (
                len(rule) != 1 + refs + args
                or any(type(i) is not int or not 0 <= i < count for i in ids)
                or (refs in (2, 3) and len(set(ids)) != refs)
                or (refs == 4 and (ids[0] == ids[1] or ids[2] == ids[3]))
            ):
                raise ValueError
            targets = [dimension(v) for v in rule[refs + 1 :]]
            if name in ("length", "radius") and targets[0] < sketch.MINIMUM:
                raise ValueError
            if name == "tangent" and abs(targets[2]) < sketch.MINIMUM:
                raise ValueError
        except (KeyError, TypeError, ValueError, ArithmeticError, SyntaxError):
            raise ConstraintError(
                "invalid_constraint", constraint_index=index
            ) from None
        result.append((name, ids, targets))
    return result


def _arc_rules(shape, contours, rules):
    # Bulges fix the turning angles, not the radii. Reduce radius to a
    # chord length scaled back to radius units for residuals. Smoothness
    # compares the outgoing and incoming tangents at the shared vertex.
    outgoing = {}
    if shape[0] in bezier.KINDS:
        edges = bezier.layout(shape)
        for j, edge in enumerate(edges):
            previous = edges[j - 1]
            if len(edge) == 4 or len(previous) == 4:
                outgoing[previous[-2], edge[0], edge[1]] = True
        for i, (name, ids, args) in enumerate(rules):
            if name == "smooth" and tuple(ids) in outgoing:
                args.append(np.eye(2))
            elif name in ("smooth", "radius"):
                raise ConstraintError("invalid_bezier_reference", constraint_index=i)
        return
    if shape[0] in sketch.CURVED:
        offset = 0
        for values in arcs.bulges(shape, contours):
            for j, value in enumerate(values):
                outgoing[offset + j, offset + (j + 1) % len(values)] = value
            offset += len(values)
    for i, (name, ids, args) in enumerate(rules):
        if name not in ("radius", "smooth"):
            continue
        try:
            a = outgoing[ids[0], ids[1]]
            if name == "radius":
                # Smaller bulges cannot meet both the sagitta floor and
                # the radius ceiling. Reject before dividing by a tiny seed.
                if not 1e-8 <= abs(a) <= 1:
                    raise ValueError
                args.append((1 + a * a) / (4 * abs(a)))
            else:
                b = outgoing[ids[1], ids[2]]
                if not a and not b:
                    raise ValueError
                angle = 2 * (math.atan(a) + math.atan(b))
                c, s = math.cos(angle), math.sin(angle)
                args.append(np.array([[c, -s], [s, c]]))
        except (KeyError, ValueError, ArithmeticError):
            raise ConstraintError("invalid_arc_reference", constraint_index=i) from None


def _system(points, basis, rules):
    """Return residuals and their analytical derivatives w.r.t. all coordinates."""
    errors = []
    jac = []
    owners = []

    def append(index, value, gradient):
        errors.append(value)
        jac.append(gradient)
        owners.append(index)

    for i, (name, ids, args) in enumerate(rules):
        a = ids[0]
        if name in ("at", "u", "v"):
            for k in (0, 1) if name == "at" else (int(name == "v"),):
                append(i, points[a, k] - args[k if name == "at" else 0], basis[a, k])
            continue
        b = ids[1]
        ab = points[b] - points[a]
        dab = basis[b] - basis[a]
        if name in ("du", "dv", "horizontal", "vertical"):
            k = int(name in ("dv", "horizontal"))
            append(i, ab[k] - (args[0] if args else 0), dab[k])
        elif name == "midpoint":
            c = ids[2]
            for k in (0, 1):
                append(
                    i,
                    points[a, k] - (points[b, k] + points[c, k]) / 2,
                    basis[a, k] - (basis[b, k] + basis[c, k]) / 2,
                )
        elif name in ("mirror_u", "mirror_v"):
            k = int(name == "mirror_v")
            append(
                i,
                (points[a, k] + points[b, k]) / 2 - args[0],
                (basis[a, k] + basis[b, k]) / 2,
            )
            append(i, ab[1 - k], dab[1 - k])
        else:
            length = np.linalg.norm(ab)
            if length < 1e-9:
                raise ConstraintError(
                    "degenerate_constraint_segment", constraint_index=i
                )
            if name in ("length", "radius"):
                scale = args[1] if name == "radius" else 1
                append(i, scale * length - args[0], scale * ((ab / length) @ dab))
                continue
            if name == "tangent":
                # Signed distance of the datum centre from directed line AB.
                unit = ab / length
                derivative = (dab - np.outer(unit, unit @ dab)) / length
                normal = unit[[1, 0]] * [-1, 1]
                dnormal = derivative[[1, 0]] * np.array([[-1], [1]])
                relative = np.array(args[:2]) - points[a]
                append(
                    i,
                    relative @ normal - args[2],
                    relative @ dnormal - normal @ basis[a],
                )
                continue
            if name == "smooth":
                c, d = ids[1:]
                ab, dab = args[0] @ ab, args[0] @ dab
            else:
                c, d = ids[2:]
            cd = points[d] - points[c]
            dcd = basis[d] - basis[c]
            other = np.linalg.norm(cd)
            if other < 1e-9:
                raise ConstraintError(
                    "degenerate_constraint_segment", constraint_index=i
                )
            if name == "equal":
                append(i, length - other, (ab / length) @ dab - (cd / other) @ dcd)
                continue
            # Normalize the second segment so the residual is in millimetres.
            unit = cd / other
            derivative = (dcd - np.outer(unit, unit @ dcd)) / other
            if name in ("parallel", "smooth"):
                unit = unit[[1, 0]] * [1, -1]
                derivative = derivative[[1, 0]] * np.array([[1], [-1]])
            append(i, ab @ unit, unit @ dab + ab @ derivative)
    return np.array(errors), np.array(jac), owners


def solve(shape, contours, rules, dimension):
    points = np.vstack(contours)
    rules = _parse(rules, len(points), dimension)
    _arc_rules(shape, contours, rules)
    basis = np.eye(points.size).reshape(*points.shape, points.size)
    for iteration in range(MAX_ITERATIONS + 1):
        residual, jac, owners = _system(points, basis, rules)
        worst = int(np.argmax(abs(residual)))
        error = float(abs(residual[worst]))
        if error <= TOL:
            break
        delta = np.linalg.lstsq(jac, -residual, rcond=1e-10)[0].reshape(points.shape)
        # Backtrack rather than accepting a longer step that worsens the fit.
        for n in range(10):
            trial = points + delta * (0.5**n)
            if not (abs(trial) <= 10000).all():
                continue
            try:
                new = _system(trial, basis, rules)[0]
            except ConstraintError:
                continue
            if new @ new < residual @ residual and iteration < MAX_ITERATIONS:
                points = trial
                break
        else:
            raise ConstraintError(
                "constraint_conflict_or_no_convergence",
                constraint_index=owners[worst],
                max_residual_mm=error,
            )
    # Check the actual rounded coordinates that will enter OCC, not the iterate.
    points = points.round(11)
    residual, jac, owners = _system(points, basis, rules)
    error = float(max(abs(residual)))
    if error > 2 * TOL:
        raise ConstraintError("constraint_precision", max_residual_mm=error)
    # A small residual can hide large positional uncertainty at a tangent
    # intersection. Scale each equation before assessing local sensitivity.
    norms = np.linalg.norm(jac, axis=1)
    scaled = jac / np.where(norms > 1e-12, norms, 1.0)[:, None]
    singular = np.linalg.svd(scaled, compute_uv=False)
    rank = int(np.count_nonzero(singular > singular[0] * 1e-9))
    stats = {
        "equations": len(jac),
        "rank": rank,
        "degrees_of_freedom": points.size - rank,
        "redundant_equations": len(jac) - rank,
        "max_residual_mm": error,
        "iterations": iteration,
    }
    if rank < points.size:
        raise ConstraintError("underconstrained_or_singular", **stats)
    if rank < len(jac):
        raise ConstraintError("redundant_constraints", **stats)
    stats["condition_number"] = float(singular[0] / singular[-1])
    if stats["condition_number"] > MAX_CONDITION:
        raise ConstraintError("ill_conditioned_constraints", **stats)
    for i, (name, ids, args) in enumerate(rules):
        if name == "smooth":
            a, b, c = points[ids]
            if (args[0] @ (b - a)) @ (c - b) <= 0:
                raise ConstraintError("reversed_tangent", constraint_index=i)
        if name == "tangent":
            a, b = points[ids]
            fraction = (np.array(args[:2]) - a) @ (b - a) / ((b - a) @ (b - a))
            if not -TOL <= fraction <= 1 + TOL:
                raise ConstraintError("tangent_outside_segment", constraint_index=i)
    result = shape[: sketch.header(shape)]
    values = arcs.bulges(shape, contours)
    offset = 0
    for loop in contours:
        solved = points[offset : offset + len(loop)]
        if shape[0] in sketch.CURVED:
            solved = np.column_stack((solved, next(values)))
        if shape[0] in bezier.KINDS:
            # Handles are solved like anchors. Preserve the integer grammar
            # separately rather than coercing edge codes to floating point.
            result.append(len(loop))
            for point, code in zip(
                solved.tolist(), shape[sketch.header(shape) + 3 :: 3], strict=True
            ):
                result.extend([*point, code])
        else:
            result.extend([len(loop), *solved.ravel().tolist()])
        offset += len(loop)
    return result, stats
