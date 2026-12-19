"""Freeze the brief, probes and sibling interventions before measuring anything."""

from copy import deepcopy
from itertools import product

from designs import key

from .inspect import requirements
from .program import compile_steps, identifier, number


def batch_identity(cases):
    """Bind the exact planned population (order independent) to every row."""
    return key(
        sorted(
            (c["id"], c["parent"], c["child"], c["contract"], c["kind"], c["target"])
            for c in cases
        )
    )


def measurement_key(facts):
    """Conservative collision screen, not a proof of geometric equivalence."""
    return tuple(
        round(v, 7)
        for v in (
            facts["volume_mm3"],
            facts["area_mm2"],
            *facts["center_mm"],
            *facts.get("inertia_mm5", []),
            *facts["bounds"],
        )
    )


def variants(document):
    """Nominal, robust parameter tests, positive controls, then faulty edits."""
    if not isinstance(document, dict) or set(document) != {
        "family",
        "brief",
        "source",
        "parameters",
        "spec",
        "program",
        "edits",
    }:
        raise ValueError("unexpected or missing design fields")
    family = identifier(document["family"])
    if any(
        not isinstance(document[k], str) or not document[k].strip()
        for k in ("brief", "source")
    ):
        raise ValueError("missing brief or provenance")
    params = document["parameters"]
    if not isinstance(params, dict) or len(params) > 6:
        raise ValueError("maximum six parameter axes")
    for name, values in params.items():
        identifier(name)
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= 8
            or len(set(map(number, values))) != len(values)
        ):
            raise ValueError("each axis needs 1..8 unique values")
    names = sorted(params)
    grid = product(*(params[name] for name in names))
    nominal = dict(zip(names, next(grid), strict=True))
    steps = document["program"]
    # Only the parameter grid must realize the exact advertised features.
    # An intentional alternative can replace them; functional regions always apply.
    if not isinstance(document["spec"], dict):
        raise TypeError("expected a spec object")
    spec = deepcopy(document["spec"])
    parameter_regions = spec.pop("parameter_regions", [])
    if not isinstance(parameter_regions, list):
        raise TypeError("parameter_regions must be an array")
    if "cad_only" in spec:
        raise ValueError("cad_only must be declared on parameter fixtures only")
    exact = []
    for region in parameter_regions:
        if not isinstance(region, dict):
            raise TypeError("expected a parameter fixture")
        scope = region.pop("cad_only", False)
        if type(scope) is not bool:
            raise ValueError("cad_only must be Boolean")
        if scope:
            exact.append(region["id"])
    requirements(spec, nominal)
    compile_steps(steps, nominal)
    used = {v[1:] for s in steps for v in s["shape"][1:] if isinstance(v, str)}
    if used != set(params):
        raise ValueError("every declared axis must occur in the program")
    base = key([family, steps, nominal])
    sibling_ids = set()
    resolved_programs = set()

    def case(name, kind, values, program, target=None):
        if name in sibling_ids:
            raise ValueError(f"duplicate case {name}")
        sibling_ids.add(name)
        compiled = compile_steps(program, values)
        signature = tuple((s["op"], tuple(s["shape"])) for s in compiled)
        if signature in resolved_programs:
            raise ValueError(f"duplicate resolved program {name}")
        resolved_programs.add(signature)
        resolved_spec = spec
        if parameter_regions and kind in ("nominal", "probe"):
            resolved_spec = {**spec, "regions": spec["regions"] + parameter_regions}
            if exact:
                resolved_spec["cad_only"] = exact
        requirements(resolved_spec, values)
        return {
            "id": family + "-" + name,
            "family": family,
            "kind": kind,
            "target": target,
            "contract": key([family, document["brief"], params, document["spec"]]),
            "parent": base,
            "child": key([family, program, values]),
            "steps": compiled,
            "values": values,
            "spec": resolved_spec,
            "source": document["source"],
            "brief": document["brief"],
        }

    yield case("nominal", "nominal", nominal, steps)
    for i, point in enumerate(grid, 1):
        if i >= 64:
            raise ValueError("parameter product exceeds 64")
        yield case(f"probe_{i}", "probe", dict(zip(names, point, strict=True)), steps)
    edits = document["edits"]
    if not isinstance(edits, list) or len(edits) > 64:
        raise ValueError("expected at most 64 edits")
    for edit in edits:
        if (
            not isinstance(edit, dict)
            or set(edit) != {"id", "kind", "step", "replace", "target"}
            or edit["kind"] not in ("control", "mutant")
        ):
            raise ValueError("expected control or mutant with a named step and target")
        target = edit["target"]
        if edit["kind"] == "control":
            if target is not None:
                raise ValueError("positive control cannot target a violation")
        elif not isinstance(target, str) or target not in {
            "single_solid",
            "envelope",
            *({"topology"} if "topology" in spec else set()),
            *("openings:" + side for side in spec.get("openings", {})),
            *("region:" + r["id"] for r in spec["regions"]),
        }:
            raise ValueError("unknown target")
        altered = deepcopy(steps)
        idx = [step["id"] for step in steps].index(edit["step"])
        if edit["replace"] is None:
            del altered[idx]
        else:
            altered[idx]["shape"] = edit["replace"]
        if altered == steps:
            raise ValueError("empty intervention")
        yield case(identifier(edit["id"]), edit["kind"], nominal, altered, target)
