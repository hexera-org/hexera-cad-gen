"""Bounded multi-part recipes. Resolve shared dimensions before kernel dispatch."""

import math
import re
import subprocess
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import bezier, privacy, skin
from ..isolation import ENV, kernel
from ..program import identifier, number
from ..recheck import stable_step
from ..strict import key, loads
from . import (
    attachment,
    critic,
    fit,
    history,
    language,
    placement,
    recipes,
    seats,
    session,
)


def _profile(chord, ratio):
    """Tangent-matched cubic fit to the finite-edge NACA 00xx thickness law.

    Parameterize by sqrt(x/c) to avoid a singular derivative at the nose.
    Each pair gives fitted distances along the analytic endpoint tangents.
    """
    if not 50 <= chord <= 3000 or not 0.06 <= ratio <= 0.24:
        raise ValueError("unsupported airfoil proportions")

    def endpoint(s, k):
        y = 0.2969 * s - 0.126 * s**2 - 0.3516 * s**4 + 0.2843 * s**6 - 0.1015 * s**8
        dy = 0.2969 - 0.252 * s - 1.4064 * s**3 + 1.7058 * s**5 - 0.812 * s**7
        return [chord * (s * s + 2 * s * k), 5 * ratio * chord * (y + k * dy)]

    knots = [0, 0.35, 0.75, 1]
    handles = [
        (0.12721180200651, 0.10522522702522),
        (0.17999934912607, 0.09282112016319),
        (0.09008662005743, 0.07089452469524),
    ]
    upper = [endpoint(0, 0)]
    for i, (a, b) in enumerate(handles):
        upper.extend(
            [
                endpoint(knots[i], a),
                endpoint(knots[i + 1], -b),
                endpoint(knots[i + 1], 0),
            ]
        )
    # Upper trailing edge to nose to lower trailing edge, then a finite flat.
    points = upper[::-1] + [[x, -y] for x, y in upper[1:]]
    return [
        v
        for i, p in enumerate(points)
        for v in (*p, 1 if i == 18 else 0 if i % 3 else 3)
    ]


def _expand(step, values):
    shape = step["shape"]
    if shape[0] == "foil_stations":
        if set(step) != {"id", "op", "shape"} or len(shape) not in (13, 19, 25, 31):
            raise ValueError("expected two to five foil stations")
        sections = []
        for i in range(1, len(shape), 6):
            z, x, y, chord, ratio, twist = [
                language.scalar(v, values, set()) for v in shape[i : i + 6]
            ]
            if abs(twist) > 45:
                raise ValueError("unsupported station twist")
            c, s = math.cos(math.radians(twist)), math.sin(math.radians(twist))
            profile = _profile(chord, ratio)
            sections.append(z)
            for u, v in zip(profile[::3], profile[1::3], strict=True):
                sections.extend([x + c * u - s * v, y + s * u + c * v])
        return {
            **step,
            "shape": [
                "skin",
                0,
                0,
                0,
                0,
                0,
                1,
                1,
                0,
                0,
                19,
                (len(shape) - 1) // 6,
                *profile[2::3],
                *sections,
            ],
        }
    if shape[0] != "symmetric_foil":
        count = step.get("repeat")
        if isinstance(count, str) and count.startswith("$"):
            # Evaluate the turn fraction first in a circular feature pattern.
            # The ordinary scalar evaluator still enforces its intermediate cap.
            name = identifier(count[1:])
            pattern = rf"(?<=[=(+*-])360\s*\*\s*idx\s*/\s*{name}\b"
            return {
                **step,
                "shape": [
                    re.sub(pattern, f"(360*(idx/{name}))", v)
                    if isinstance(v, str) and v.startswith("=")
                    else v
                    for v in shape
                ],
            }
        return step
    if set(step) != {"op", "shape", "id"} or len(shape) != 7:
        raise ValueError("expected symmetric_foil x y z depth chord thickness_ratio")
    x, y, z, depth, chord, ratio = [
        language.scalar(v, values, set()) for v in shape[1:]
    ]
    return {**step, "shape": ["bezier", x, y, z, depth, 19, *_profile(chord, ratio)]}


def _dimensions(values, overrides):
    """Resolve the bounded dependency graph once per setting, before instancing."""
    if not isinstance(overrides, dict) or overrides.keys() - values.keys():
        raise ValueError("unknown dimension")
    if values.keys() & {"station", "idx"}:
        raise ValueError("reserved dimension name")
    resolved = {}
    for name, value in values.items():
        identifier(name)
        if not isinstance(value, str):
            resolved[name] = number(value)
    if overrides.keys() - resolved.keys():
        raise ValueError("cannot override a derived dimension")
    resolved.update({k: number(v) for k, v in overrides.items()})
    visiting = set()

    # scalar reads only membership and item access. A lazy lookup preserves
    # its syntax, node and arithmetic limits without reparsing dependencies.
    class Dimensions:
        def __contains__(self, name):
            return name in values

        def __getitem__(self, name):
            if name in visiting:
                raise ValueError("cyclic product dimensions")
            if name not in resolved:
                visiting.add(name)
                try:
                    resolved[name] = number(language.scalar(values[name], self, set()))
                except (ArithmeticError, SyntaxError, RecursionError):
                    raise ValueError("invalid dimension expression") from None
                finally:
                    visiting.remove(name)
            return resolved[name]

    env = Dimensions()
    return {name: env[name] for name in values}


def _layout(recipe, overrides=None):
    privacy.check_payload(recipe)
    if not isinstance(recipe, dict) or set(recipe) - {"motion"} != {
        "dimensions",
        "parts",
    }:
        raise ValueError("expected dimensions and parts")
    values = recipe["dimensions"]
    parts = recipe["parts"]
    if (
        not isinstance(values, dict)
        or len(values) > 48
        or not isinstance(parts, list)
        or not 1 <= len(parts) <= 24
    ):
        raise ValueError("invalid product size")
    if overrides is None:
        overrides = {}
    env = _dimensions(values, overrides)
    result = {}
    frames = {}
    for part in parts:
        if not isinstance(part, dict) or set(part) - {"count", "installation"} != {
            "name",
            "program",
            "regions",
            "bounds",
        }:
            raise ValueError("invalid member")
        name = identifier(part["name"])
        count = language.scalar(part.get("count", 1), env, set())
        if type(count) is not int or not 1 <= count <= 24 - len(result):
            raise ValueError("invalid member count")
        for index in range(count):
            tag = identifier(f"{name}_{index}" if "count" in part else name)
            if tag in result:
                raise ValueError("duplicate member")
            local = {**env, "station": index}
            if "installation" in part:
                frames[tag] = placement.frame(part["installation"], local)
            source = part["program"]
            if not isinstance(source, list) or not 1 <= len(source) <= 64:
                raise ValueError("invalid feature list")
            for step in source:
                if (
                    not isinstance(step, dict)
                    or not isinstance(step.get("shape"), list)
                    or not step["shape"]
                ):
                    raise ValueError("missing feature shape")
            steps = [_expand(step, local) for step in source]
            program, _ = language.lower(steps, local)
            if part["bounds"] == "profile":
                stock = program[0]["shape"]
                if stock[0] == "skin":
                    bounds = skin.properties(stock)["bounds"]
                elif stock[0] in bezier.KINDS:
                    bounds = bezier.properties(stock)["bounds"]
                else:
                    raise ValueError("profile bounds require cubic stock")
            else:
                if not isinstance(part["bounds"], list) or len(part["bounds"]) != 6:
                    raise ValueError("invalid member bounds")
                bounds = [language.scalar(v, local, set()) for v in part["bounds"]]
            task = {
                "schema": "data-gen/task/1",
                "public": {
                    "brief": f"Product component {tag} (mm).",
                    "parameters": {},
                    "bounds": bounds,
                },
                "private": {"regions": language.gauges(part["regions"], local)},
            }
            session.validate(task)
            result[tag] = (program, task)
    from . import articulation

    motion = (
        articulation.contract(recipe["motion"], result, env)
        if "motion" in recipe
        else None
    )
    return result, frames, motion


def expand(recipe, overrides=None):
    return _layout(recipe, overrides)[0]


def build(folder, program, task):
    grid, spec = session.validate(task)
    folder.mkdir(mode=0o700)
    result = session.evaluate(program, grid, spec, folder, public=task["public"])
    if result["status"] != "passed_checks":
        raise ValueError(f"{folder.name}: {result['status']}")
    step = folder / "model.step"
    record = history.recover(step, replay=True)
    if key(record["history"]["source"]["program"]) != key(program):
        raise ValueError("changed member history")
    facts = record["history"]["measured_step"]
    return {
        "step_sha256": record["step_sha256"],
        **{k: facts[k] for k in ("volume_mm3", "bounds", "faces", "boundary_euler")},
    }


def assemble(
    folder,
    rows,
    *,
    solids=None,
    filename="assembly.step",
    output=None,
    journals=False,
    bearing_seats=None,
):
    names = list(rows)
    request = {"hashes": [r["step_sha256"] for r in rows.values()]}
    declared = {}
    if bearing_seats is not None:
        if output is not None or journals:
            raise ValueError("static seats only")
        declared = seats.contract(names, bearing_seats)
        request["seats"] = list(declared.values())
    if journals:
        request["journals"] = True
    if output is not None:
        request["output"] = {"index": names.index(output[0]), "point_mm": output[1]}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for i, name in enumerate(names):
            (work / f"part{i}.step").write_bytes(
                critic._artifact(folder, f"{name}/model.step")
                if solids is None
                else solids[name]
            )
        subprocess.run(
            kernel(work, "cad.product_worker", attachment.encode(request).decode()),
            check=True,
            timeout=100,
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        report = loads(critic._artifact(work, "measurements.json"))
        step = stable_step(critic._artifact(work, "assembly.step", 32 * 1024**2))
    if report["request_id"] != key(request) or report[
        "assembly_sha256"
    ] != attachment.digest(step):
        raise ValueError("unbound assembly geometry")
    if output is not None and (
        not fit._point(report["vertex_mm"])
        or math.dist(output[1], report["vertex_mm"]) > 1e-5
    ):
        raise ValueError("incorrect installed output vertex")
    for measured, volume in zip(
        report["signatures"],
        sorted(r["volume_mm3"] for r in rows.values()),
        strict=True,
    ):
        if not math.isclose(measured[0], volume, rel_tol=1e-7, abs_tol=1e-6):
            raise ValueError("changed assembly volume")
    for pair, row in zip(
        combinations(range(len(rows)), 2), report["pairs"], strict=True
    ):
        if row.pop("indices") != list(pair):
            raise ValueError("incorrect pair order")
        if pair in declared:
            seats.verify(declared[pair], row)
        elif fit.verdict(row, 0) != "clear":
            raise ValueError("overlapping or unresolved product interface")
        row["parts"] = [names[i] for i in pair]
    if journals or declared:
        report["walls"] = dict(zip(names, report["walls"], strict=True))
    (folder / filename).write_bytes(step)
    return report


def run(root, recipe, *, overrides=None, replay=False):
    members, frames, motion = _layout(recipe, overrides)
    if replay:
        recipes.private(root)
    elif root.exists() or root.is_symlink():
        raise ValueError("use a new product directory")
    with TemporaryDirectory(dir=root.parent) as tmp:
        work = Path(tmp)
        rows = {name: build(work / name, *item) for name, item in members.items()}
        report = {
            "schema": "data-gen/product/1",
            "recipe_id": key(recipe),
            "overrides": overrides or {},
            "members": rows,
            "manufacturing_qualified": False,
        }
        extra = []
        if frames or motion:
            from . import articulation

            extra = articulation.check(work, report, frames, motion)
        else:
            report["assembly"] = assemble(work, rows)
        (work / "product.json").write_bytes(attachment.encode(report))
        (work / "recipe.json").write_bytes(attachment.encode(recipe))
        if replay:
            for name in extra:
                if (
                    critic._artifact(root, name, 32 * 1024**2)
                    != (work / name).read_bytes()
                ):
                    raise ValueError("changed installation evidence")
            if (
                critic._artifact(root, "assembly.step", 32 * 1024**2)
                != (work / "assembly.step").read_bytes()
            ):
                raise ValueError("changed product assembly")
            for name in [
                "recipe.json",
                "product.json",
                *[
                    f"{tag}/{part}"
                    for tag in rows
                    for part in ("model.step", "model.step.json")
                ],
            ]:
                if critic._artifact(root, name) != (work / name).read_bytes():
                    raise ValueError("changed product evidence")
        else:
            work.rename(root)
    return {
        "product_id": key(report),
        "members": len(rows),
        "pairs_checked": len(report["assembly"]["pairs"]),
        **({"motion": report["motion"]["summary"]} if motion else {}),
        "replayed": replay,
        "manufacturing_qualified": False,
    }
