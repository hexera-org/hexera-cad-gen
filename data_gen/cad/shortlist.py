"""Bounded analytical prefilter, isolated from STEP adjudication and private tasks."""

import math
from copy import deepcopy
from itertools import product
from pathlib import Path

import gmsh
import numpy as np

from .. import bezier
from ..crosscheck import constructive_margin, interfaces
from ..inspect import requirements
from ..local import depth
from ..program import build, identifier
from ..run import write
from ..sketch import header
from ..strict import key, loads
from .constraints import SIGNATURES
from .finishing import OPS as FINISHES
from .finishing import tools
from .language import gauges, lower


def variables_for(program, variables):
    if not program or not isinstance(variables, list) or not 1 <= len(variables) <= 4:
        raise ValueError("invalid fit request")
    finished = any(s["op"] in FINISHES for s in program)
    features = {step["id"]: step for step in program}
    space = {}
    for var in variables:
        if not isinstance(var, dict) or set(var) - {"constraint"} != {
            "id",
            "slot",
            "choices",
        }:
            raise ValueError("invalid variable")
        name, slot, choices = identifier(var["id"]), var["slot"], var["choices"]
        target = features.get(name, {})
        if target.get("op") == "shell" and slot != 1:
            raise ValueError("fit only shell thickness, never opening roles")
        if finished and (
            target.get("op") not in FINISHES or slot != 1 or "constraint" in var
        ):
            raise ValueError("fit only finish sizes on a finished solid")
        rule_index = var.get("constraint")
        first = 1
        slots = target.get("shape", [])
        if "constraint" in var:
            rules = target.get("constraints", [])
            if type(rule_index) is not int or not 0 <= rule_index < len(rules):
                raise ValueError("invalid constraint index")
            slots = rules[rule_index]
            first = 1 + SIGNATURES[slots[0]][0]
        elif "constraints" in target:
            slots = slots[: header(slots)]
        elif slots and slots[0] == "nurbs" and type(slot) is int and 10 <= slot <= 12:
            raise ValueError("fit only NURBS dimensions, weights and knots")
        elif slots and slots[0] == "skin" and type(slot) is int:
            n, k = slots[10:12]
            if type(n) is not int or type(k) is not int:
                raise ValueError("skin fit requires literal counts")
            guides = 12 + n + k * (1 + 2 * n)
            if 10 <= slot < 12 + n or (slot >= guides and (slot - guides) % 4 < 2):
                raise ValueError("fit only skin dimensions and slopes")
        elif (
            slots
            and slots[0] in bezier.KINDS
            and type(slot) is int
            and slot >= header(slots)
            and (slot - header(slots)) % 3 == 0
        ):
            raise ValueError(
                "fit only bezier dimensions, never point count or edge codes"
            )
        if (
            name not in features
            or type(slot) is not int
            or not first <= slot < len(slots)
            or (name, rule_index, slot) in space
            or not isinstance(choices, list)
            or not 2 <= len(choices) <= 8
            or any(type(c) not in (int, float, str) for c in choices)
            or len(set(choices)) != len(choices)
        ):
            raise ValueError("invalid fit variable")
        space[name, rule_index, slot] = choices
    if math.prod(map(len, space.values())) > 512:
        raise ValueError("too many combinations")
    return space


def changes(program, space, indices):
    if len(indices) != len(space):
        raise ValueError("incomplete fit")
    source = {step["id"]: step for step in program}
    edits = {}
    for ((name, rule_index, slot), choices), index in zip(
        space.items(), indices, strict=True
    ):
        if type(index) is not int or not 0 <= index < len(choices):
            raise ValueError("invalid choice index")
        if name not in edits:
            edits[name] = deepcopy(source[name])
        target = (
            edits[name]["shape"]
            if rule_index is None
            else edits[name]["constraints"][rule_index]
        )
        target[slot] = choices[index]
    return list(edits.values())


def _interfaces(shape):
    yield from interfaces(shape)
    if shape[0] in ("box", "rotbox"):
        # A round can just clip a gauge corner while clearing every face
        # center. Sample the body diagonals on both sides of each vertex.
        center = np.array(shape[1:4], float)
        half = np.array(shape[4:7], float) / 2
        axes = np.eye(3)
        if shape[0] == "rotbox":
            center[2] += half[2]
            angle = math.radians(shape[7])
            c, s = math.cos(angle), math.sin(angle)
            axes[:2, :2] = [[c, s], [-s, c]]
        else:
            center += half
        for signs in product((-1, 1), repeat=3):
            yield (
                center + (signs * half) @ axes,
                np.asarray(signs) @ axes / math.sqrt(3),
            )


def _witnesses(bounds, regions, values):
    spec = {"bounds": bounds, "regions": gauges(regions, values, preview=True)}
    _, probes = requirements(spec, values)
    envelope = ["box", *bounds[:3], *np.subtract(bounds[3:], bounds[:3])]
    groups = []
    for probe in probes.values():
        # Straddle interfaces on several scales and retain only points strictly
        # inside the requested predicate. Include exclusions for annular lands.
        seeds, directions = map(
            np.array,
            zip(
                *(
                    pair
                    for shape in [probe[1], *probe[2]]
                    for pair in _interfaces(shape)
                ),
                strict=True,
            ),
        )
        offsets = np.array([1e-5, 0.01, 0.1, 0.5, 1.0])
        points = (
            seeds[:, None, :]
            + directions[:, None, :] * np.r_[offsets, -offsets][None, :, None]
        ).reshape(-1, 3)
        points = points[depth(points, probe, envelope) > 1e-7]
        if not len(points):
            raise ValueError("gauge has no interior witnesses")
        if len(points) > 128:
            points = points[np.linspace(0, len(points) - 1, 128, dtype=int)]
        groups.append((points, 1 if probe[0] == "material" else -1))
    return np.vstack([p for p, _ in groups]), np.concatenate(
        [np.full(len(p), s) for p, s in groups]
    )


def _fixed_rails(program, grid):
    """Resolve actual incumbent edge frames once per setting, inside the sandbox."""
    if not gmsh.isInitialized():
        raise ValueError("finish screening requires the isolated kernel")
    frames = []
    for values in grid:
        gmsh.clear()
        gmsh.model.add("fit")
        trace = []
        build(lower(program, values)[0], trace)
        frames.append(
            {
                i: step["selected_edges"]
                for i, step in enumerate(trace)
                if step["op"] in FINISHES
            }
        )
    return frames


def rank(program, variables, bounds, regions, grid):
    space = variables_for(program, variables)
    witnesses = [_witnesses(bounds, regions, v) for v in grid]
    frames = _fixed_rails(program, grid) if program[-1]["op"] in FINISHES else None
    scores = []
    seen = set()
    duplicates = 0
    total = 0
    base = {s["id"]: s for s in program}
    for indices in product(*(range(len(c)) for c in space.values())):
        total += 1
        edited = base.copy()
        edited.update({s["id"]: s for s in changes(program, space, indices)})
        candidate = list(edited.values())
        if candidate == program:
            continue
        losses = []
        try:
            compiled = [
                lower(candidate, values, require_all=True)[0] for values in grid
            ]
            # Equal resolved programs over the sampled settings must not crowd
            # out other candidates. This is not geometric deduplication.
            signature = tuple(
                tuple((s["op"], *s["shape"]) for s in steps) for steps in compiled
            )
            if signature in seen:
                duplicates += 1
                continue
            seen.add(signature)
            for i, (steps, (points, sign)) in enumerate(
                zip(compiled, witnesses, strict=True)
            ):
                if frames is not None:
                    # Approximate only. The measured search must reselect and
                    # check all of these rails on the rebuilt candidate.
                    for index, rails in frames[i].items():
                        steps[index]["selected_edges"] = rails
                steps = tools(steps)
                deficit = np.maximum(
                    0, 1e-8 - sign * constructive_margin(points, steps)
                )
                if not np.isfinite(deficit).all():
                    raise ValueError("nonfinite margin")
                losses.append(
                    float(np.mean(deficit > 0) + np.mean(deficit / (1 + deficit)))
                )
        except (ValueError, ArithmeticError):
            continue
        scores.append({"indices": indices, "losses": losses})
    scores.sort(key=lambda s: (max(s["losses"]), sum(s["losses"]), s["indices"]))
    return {
        "total": total,
        "scored": len(scores),
        "duplicates": duplicates,
        "witness_counts": [len(p) for p, _ in witnesses],
        "ranking": scores,
    }


if __name__ == "__main__":
    work = Path("/work")
    data = loads((work / "space.json").read_bytes())
    gmsh.initialize([], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        result = rank(**data)
    finally:
        gmsh.finalize()
    write(work / "ranking.json", result)
    write(
        work / "top.json",
        {k: v for k, v in result.items() if k != "ranking"}
        | {"top": result["ranking"][:3], "digest": key(result)},
    )
