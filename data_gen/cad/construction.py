"""Resolve declared parameter inputs into an ordered, executable construction graph."""

from ..program import identifier, number
from ..strict import key
from . import language


def resolve(record, overrides):
    source = record["source"]
    values = source["values"]
    if (
        not isinstance(overrides, dict)
        or not isinstance(values, dict)
        or not overrides.keys() <= values.keys()
        or len(values) > 6
    ):
        raise ValueError("invalid parameter edit")
    edited = values | overrides
    for name, value in edited.items():
        identifier(name)
        number(value)
    recipe = source["recipe"]
    if (
        recipe not in (language.VERSION, "data-gen/program/1")
        or source["axes"].keys() != edited.keys()
    ):
        raise ValueError("unsupported source")
    if any(v not in source["axes"][k] for k, v in edited.items()):
        raise ValueError("edit outside declared axes")
    program = source["program"]
    deps = []
    language.lower(program, edited, require_all=True, dependencies=deps)
    return program, edited, deps


def construction(record):
    program, values, deps = resolve(record, {})
    source = record["source"]
    family = record["family"]
    recipe = source["recipe"]
    if recipe == language.VERSION:
        public = {
            "brief": record["intent"]["authored"],
            "bounds": record["intent"]["bounds"],
            "parameters": source["axes"],
        }
        identity = key([recipe, program, public])
    else:
        job = {"family": family, "brief_id": source["brief_id"], "program": program}
        identity = key([recipe, job])
    if identity != record["design_id"]:
        raise ValueError("design identity mismatch")
    solutions = []
    literal, indices = language.lower(program, values, solutions=solutions)
    graph = []
    for i, (feature, inputs) in enumerate(zip(program, deps, strict=True)):
        graph.append(
            {
                "feature": feature["id"],
                "parameters": inputs,
                "input_body_after": program[i - 1]["id"] if i else None,
                "operations": [j for j, source in enumerate(indices) if source == i],
            }
        )
        if "constraints" in feature:
            graph[-1]["solutions"] = [
                {"setting_index": 0, **s} for s in solutions if s["source_index"] == i
            ]
    return literal, graph


def edit_effects(record):
    """Observed one-variable contrasts, not derivatives or inferred constraints."""
    nominal = record["source"]["values"]
    settings = record["tested_settings"]
    if not 1 <= len(settings) <= 64 or settings[0]["values"] != nominal:
        raise ValueError("missing nominal observation")
    effects = []
    for index, item in enumerate(settings[1:], 1):
        changed = [
            name for name, value in nominal.items() if item["values"][name] != value
        ]
        if len(changed) != 1:
            continue
        effects.append(
            {
                "parameter": changed[0],
                "setting_index": index,
                "delta": {
                    k: item[k] - settings[0][k]
                    for k in ("volume_mm3", "area_mm2", "faces", "boundary_euler")
                },
            }
        )
        for field in ("center_mm", "inertia_mm5"):
            if field in item:
                effects[-1]["delta"][field] = [
                    a - b for a, b in zip(item[field], settings[0][field], strict=True)
                ]
    return effects


def probe(record, overrides):
    try:
        program, values, _ = resolve(record, overrides)
        language.lower(program, values)
        bounds = record["measured_step"]["bounds"]
        if not isinstance(bounds, list) or len(bounds) != 6:
            raise ValueError("missing bounds")
        return {"program": program, "values": values, "bounds": bounds}
    except (
        IndexError,
        KeyError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ) as exc:
        raise ValueError("invalid history") from exc
