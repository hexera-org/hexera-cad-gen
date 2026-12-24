"""Bounded session expressions and patterns. Lower to the existing literal CAD IR."""

import ast
import math
import operator
import re
from functools import partial

import numpy as np

from ..arcs import ArcError
from ..bezier import BezierError
from ..loft import LoftError
from ..program import compile_steps, identifier, number
from ..sketch import ARC_ITEMS, KINDS, header, loops
from ..skin import MAX_ITEMS as SKIN_ITEMS
from ..sweep import SweepError
from . import shell
from .constraints import ConstraintError, solve
from .finishing import OPS as FINISHES
from .finishing import selector

VERSION = "data-gen/features/2"
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
TRIG = {"sin": math.sin, "cos": math.cos}


class FeatureError(ValueError):
    def __init__(self, index, code, **details):
        super().__init__(code)
        self.index = index
        self.code = code
        self.details = details


def scalar(value, env, used):
    if not isinstance(value, str):
        return number(value)

    def lookup(name):
        if name not in env:
            raise ValueError("unknown variable")
        used.add(name)
        return number(env[name])

    if value.startswith("$"):
        return lookup(identifier(value[1:]))
    if not re.fullmatch(r"=[a-z0-9_+*/(). -]{1,128}", value):
        raise ValueError("invalid formula")
    # Parse only. No eval, Python globals, calls to user code or attribute access.
    tree = ast.parse(value[1:].strip(), mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 48:
        raise ValueError("formula too large")

    def walk(node):
        if isinstance(node, ast.Constant):
            return number(node.value)
        if isinstance(node, ast.Name):
            return lookup(node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return number(OPS[type(node.op)](walk(node.left), walk(node.right)))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in TRIG
            and len(node.args) == 1
            and not node.keywords
        ):
            return TRIG[node.func.id](math.radians(walk(node.args[0])))
        raise ValueError("unsupported formula")

    return walk(tree.body)


def _count(item, values, used):
    count = item.get("repeat", 1)
    if isinstance(count, str):
        if not count.startswith("$"):
            raise ValueError("expected a parameter reference")
        count = scalar(count, values, used)
    return count


def gauges(regions, values, *, preview=False):
    """Resolve gauges only from their author's inputs, never from compiled CAD."""

    def resolve(shape, env):
        if not isinstance(shape, list) or not 2 <= len(shape) <= ARC_ITEMS:
            raise ValueError("invalid gauge shape")
        try:
            return [shape[0], *(scalar(v, env, set()) for v in shape[1:])]
        except (SyntaxError, ArithmeticError):
            raise ValueError("invalid gauge expression") from None

    limit = 16 if preview else 64
    if not isinstance(regions, list) or len(regions) > limit:
        raise ValueError("invalid gauge list")
    resolved = []
    names = set()
    for region in regions:
        if not isinstance(region, dict) or not {"id", "shape"} <= region.keys():
            raise ValueError("invalid gauge")
        name = identifier(region["id"])
        repeat = "repeat" in region
        count = _count(region, values, set())
        if (
            name in names
            or type(count) is not int
            or not 1 <= count <= limit - len(resolved)
            or (repeat and "idx" in values)
        ):
            raise ValueError("duplicate gauge or invalid repetition")
        names.add(name)
        exclusions = region.get("except", [])
        if not isinstance(exclusions, list) or len(exclusions) > 16:
            raise ValueError("invalid exclusions")
        for instance in range(count):
            env = {**values, "idx": instance} if repeat else values
            item = {**region, "shape": resolve(region["shape"], env)}
            if repeat:
                del item["repeat"]
                item["id"] = f"{name}_{instance}"
            if "except" in region:
                item["except"] = [resolve(s, env) for s in exclusions]
            resolved.append(item)
    return resolved


def lower(program, values, *, require_all=False, solutions=None, dependencies=None):
    if not isinstance(program, list) or not 1 <= len(program) <= 64:
        raise FeatureError(-1, "expected_1_to_64_features")
    all_used = set()
    remaining_vertices = 192
    finishes = []
    rail_count = 0
    flat = []
    sources = []
    names = set()
    for index, step in enumerate(program):
        used = set()
        if not isinstance(step, dict) or set(step) - {"repeat", "constraints"} != {
            "id",
            "op",
            "shape",
        }:
            raise FeatureError(
                index, "expected_id_op_shape_optional_repeat_constraints"
            )
        try:
            name = identifier(step["id"])
        except ValueError:
            raise FeatureError(index, "invalid_identifier") from None
        if step["op"] == "shell":
            raw = step["shape"]
            if (
                index != 1
                or len(flat) != 1
                or "repeat" in program[0]
                or set(step) != {"id", "op", "shape"}
                or not isinstance(raw, list)
                or not 2 <= len(raw) <= 8
                or raw[0] != "walls"
                or name in names
            ):
                raise FeatureError(index, "shell_requires_one_initial_solid")
            try:
                selector_shape = ["walls", scalar(raw[1], values, used), *raw[2:]]
                stock = compile_steps(flat, {})[0]["shape"]
                shell.plan(stock, selector_shape)
            except shell.ShellError as exc:
                raise FeatureError(index, str(exc)) from None
            except (ValueError, TypeError, ArithmeticError, SyntaxError):
                raise FeatureError(index, "invalid_shell_or_stock") from None
            names.add(name)
            all_used.update(used)
            if dependencies is not None:
                dependencies.append(sorted(used))
            flat.append({**step, "shape": selector_shape})
            sources.append(index)
            continue
        if step["op"] in FINISHES:
            if (
                not index
                or len(finishes) >= 8
                or name in names
                or set(step) != {"id", "op", "shape"}
                or not isinstance(step["shape"], list)
                or len(step["shape"]) not in (6, 10)
                or step["shape"][0] != "edges"
            ):
                raise FeatureError(index, "expected_terminal_finish_max_8")
            try:
                shape = ["edges", *(scalar(v, values, used) for v in step["shape"][1:])]
                selector(shape)
            except (ValueError, ArithmeticError, SyntaxError):
                raise FeatureError(index, "invalid_edge_selector") from None
            rail_count += shape[5]
            if (
                len(sources) >= 64
                or rail_count > 16
                or any(s["id"] == name for s in flat)
            ):
                raise FeatureError(index, "invalid_finish_id_or_budget")
            if dependencies is not None:
                dependencies.append(sorted(used))
            all_used.update(used)
            sources.append(index)
            names.add(name)
            finishes.append({**step, "shape": shape})
            continue
        if finishes:
            raise FeatureError(index, "booleans_must_precede_finishes")
        if name in names or step["op"] not in (("add", "cut") if index else ("add",)):
            raise FeatureError(index, "duplicate_id_or_invalid_operation")
        names.add(name)
        repeat = "repeat" in step
        try:
            count = _count(step, values, used)
        except ValueError:
            raise FeatureError(index, "invalid_repeat_expression") from None
        if (
            type(count) is not int
            or not 1 <= count <= 64 - len(flat)
            or (repeat and "idx" in values)
        ):
            raise FeatureError(index, "integer_repeat_max_64_total_idx_reserved")
        shape = step["shape"]
        if not isinstance(shape, list) or not 2 <= len(shape) <= (
            SKIN_ITEMS if shape[:1] == ["skin"] else ARC_ITEMS
        ):
            raise FeatureError(index, "invalid_shape_array")
        constrained = "constraints" in step
        if constrained and shape[0] not in KINDS:
            raise FeatureError(index, "constraints_require_sketch")
        if constrained and any(
            type(v) not in (int, float) for v in shape[header(shape) :]
        ):
            raise FeatureError(index, "expected_literal_sketch_seed")
        for instance in range(count):
            env = {**values, "idx": instance} if repeat else values
            try:
                # Sketch seed coordinates choose a solution branch; they do not
                # count as driving dimensions for an editable parameter.
                resolved = [shape[0], *(scalar(v, env, used) for v in shape[1:])]
            except (ValueError, SyntaxError, ArithmeticError):
                raise FeatureError(index, "invalid_dimension_expression") from None
            if constrained:
                try:
                    contours = loops(resolved)
                    remaining_vertices -= sum(map(len, contours))
                    if remaining_vertices < 0:
                        raise ConstraintError("max_192_constrained_vertices")
                    resolved, stats = solve(
                        resolved,
                        contours,
                        step["constraints"],
                        partial(scalar, env=env, used=used),
                    )
                except ConstraintError as exc:
                    raise FeatureError(
                        index, str(exc), instance=instance, **exc.details
                    ) from None
                except (ValueError, ArithmeticError, np.linalg.LinAlgError):
                    raise FeatureError(
                        index, "invalid_sketch_or_solver_failure", instance=instance
                    ) from None
                if solutions is not None:
                    solutions.append(
                        {"source_index": index, "operation_index": len(flat), **stats}
                    )
            label = f"{name}_{instance}" if repeat else name
            flat.append({"id": label, "op": step["op"], "shape": resolved})
            sources.append(index)
        all_used.update(used)
        if dependencies is not None:
            dependencies.append(sorted(used & values.keys()))
    if require_all and not set(values) <= all_used:
        raise FeatureError(-1, "unused_parameter")
    try:
        compiled = compile_steps(flat, {})
        compiled.extend(finishes)
        return compiled, sources
    except (ValueError, TypeError):
        # Locate the first failing prefix only when validation fails.
        for end in range(1, len(flat) + 1):
            try:
                compile_steps(flat[:end], {})
            except (ArcError, BezierError, LoftError, SweepError) as exc:
                raise FeatureError(
                    sources[end - 1], str(exc), operation_index=end - 1
                ) from None
            except (ValueError, TypeError):
                raise FeatureError(
                    sources[end - 1], "invalid_primitive_or_expanded_id"
                ) from None
        raise
