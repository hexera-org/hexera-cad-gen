"""Isolated exporter: validate nominal construction and read the actual annotated file."""

import re
from pathlib import Path

import gmsh

from .. import loft
from ..inspect import geometry_checks, import_step, shape_facts, verdict
from ..program import build
from ..recheck import stable_step
from ..strict import key, loads
from . import attachment as wire
from . import cubics, finishing, integrity, language, routes, shell, walls
from .brep import graph
from .construction import construction, edit_effects, resolve
from .history import setting


def _verify_setting(row, facts, before, trace, path, steps, features, setting_index):
    actual = setting(row["values"], facts, extended="inertia_mm5" in row)
    if key(actual) != key(row):
        raise ValueError("inconsistent setting measurements")
    _, checks = geometry_checks(facts, row["bounds"], {}, before)
    if shell.active(steps):
        check = shell.verify(path, steps, trace)
        shell.validate(path, steps, trace, check, facts)
        if min(check["thicknesses_mm"]) < walls.MIN_WEB_MM - walls.EPS:
            raise ValueError("thin shell")
        data = trace[1]["shell"]
        features[1].setdefault("shells", []).append(
            {
                "setting_index": setting_index,
                "stock": steps[0]["shape"],
                "thickness_mm": data["thickness_mm"],
                "open_roles": data["open_roles"],
                "removed_mm3": data["removed_mm3"],
                "verification": check,
            }
        )
    if cubics.standalone(steps):
        shape = steps[0]["shape"]
        cubics.validate_solid(
            shape, facts, cubics.inspect(cubics.targets(shape), complete=True)
        )
    if loft.standalone(steps):
        shape = steps[0]["shape"]
        loft.validate(shape, facts, loft.inspect(shape))
    if routes.standalone(steps):
        shape = steps[0]["shape"]
        routes.validate_sweep(
            shape, facts, routes.inspect(routes.targets(shape), complete=True)
        )
    if steps[-1]["op"] in finishing.OPS:
        checks["edge_finish"] = finishing.verify(path, steps, trace)
        rows = finishing.validate_sequence(steps, trace, checks["edge_finish"])
        # Match by source order, not expanded operation index: a preceding
        # repeated feature can have a different count at the next setting.
        for node, op, verification in zip(
            features[-len(rows) :], trace[-len(rows) :], rows, strict=True
        ):
            if node["feature"] != op["id"]:
                raise ValueError("misbound finish")
            records = node.setdefault("finishes", [])
            if setting_index and not finishing.same_selection(
                records[0]["selected_edges"], op["selected_edges"]
            ):
                raise ValueError("unstable finish selection")
            records.append(
                {
                    "setting_index": setting_index,
                    "selected_edges": op["selected_edges"],
                    "selector": op["shape"],
                    "verification": verification,
                }
            )
    if (
        not all(s["effective"] for s in trace)
        or verdict(checks) != "pass"
        or walls.screen(
            bends=any("sweep" in op for op in trace),
            ruled=any("loft" in op for op in trace),
            cubics=any("bezier" in op for op in trace),
            cones=shell.active(steps)
            or any(op["shape"][0] == "bezierturn" for op in trace),
        )["status"]
        != "pass"
    ):
        raise ValueError("invalid geometry after edit")


def _rebuild_edits(record, work, features):
    # Re-execute every non-nominal assignment, not just the scalar contrasts.
    # Reuse disposable files; never rewrite an incoming or archived STEP.
    path = work / "edit.step"
    for setting_index, row in enumerate(record["tested_settings"][1:], 1):
        program, values, _ = resolve(record, row["values"])
        solutions = []
        steps, _ = language.lower(
            program, values, require_all=True, solutions=solutions
        )
        gmsh.clear()
        gmsh.model.add("edit")
        trace = []
        build(steps, trace, export_prefixes=path)
        before = shape_facts()
        gmsh.write(str(path))
        stages = [i for i, step in enumerate(steps) if step["op"] in finishing.OPS]
        has_prefix = shell.active(steps) and len(steps) > 2
        if shell.active(steps):
            _renumber_product(shell.prefix_path(path) if has_prefix else path, 1)
        if len(stages) > 1:
            # OCC's generated PRODUCT label includes a process-local counter.
            # The original setting workers each started with product 1. Match
            # their numbering on these fresh local exports alone. Do not
            # relax stable_step or comparisons of any supplied artifacts.
            for ordinal, index in enumerate(stages, 1 + int(has_prefix)):
                artifact = (
                    path if index == stages[-1] else finishing.prefix_path(path, index)
                )
                _renumber_product(artifact, ordinal)
        facts = import_step(path)
        _verify_setting(row, facts, before, trace, path, steps, features, setting_index)
        for solution in solutions:
            features[solution["source_index"]]["solutions"].append(
                {"setting_index": setting_index, **solution}
            )


def _renumber_product(path, ordinal):
    data = path.read_bytes()
    if len(data) > wire.LIMIT:
        raise ValueError("oversized finish export")
    label = rb"(Open CASCADE STEP translator [0-9.]+ )([0-9]+)"
    pattern = rb"(= PRODUCT\(')" + label + rb"(',\s*')\2\3(')"

    def replace(match):
        product = match[2] + str(ordinal).encode("ascii")
        return match[1] + product + match[4] + product + match[5]

    renamed, count = re.subn(pattern, replace, data)
    if count != 1:
        raise ValueError("unexpected generated STEP product")
    path.write_bytes(renamed)


def run(work):
    step = (work / "input.step").read_bytes()
    source = work / "history.json"
    if source.exists():
        record = loads(source.read_bytes())
        bare = step
    else:
        bare, record = wire.extract(step)
    integrity.coverage(record)
    steps, features = construction(record)
    trace = []
    gmsh.clear()
    gmsh.model.add("candidate")
    rebuilt = work / "rebuilt.step"
    build(steps, trace, export_prefixes=rebuilt)
    before = shape_facts()
    gmsh.write(str(rebuilt))
    if stable_step(rebuilt.read_bytes()) != bare or key(trace) != key(
        record["operations"]
    ):
        raise ValueError("history does not reproduce STEP")
    facts = import_step(rebuilt)
    _verify_setting(
        record["tested_settings"][0], facts, before, trace, rebuilt, steps, features, 0
    )
    if key(facts) != key(record["measured_step"]):
        raise ValueError("inconsistent measurements")
    tools = finishing.tools(trace)
    topology = graph(facts, tools)
    _rebuild_edits(record, work, features)
    record.update(
        construction_graph=features,
        edit_effects=edit_effects(record),
        brep=topology,
        runtime={"gmsh": gmsh.__version__, "kernel": "OpenCASCADE"},
    )
    annotated = wire.attach(bare, record)
    output = work / "output.step"
    output.write_bytes(annotated)
    # Do not issue an attachment on a file that no longer decodes identically.
    if key(import_step(output)) != key(facts) or key(graph(facts, tools)) != key(
        record["brep"]
    ):
        raise ValueError("annotated STEP geometry changed")


if __name__ == "__main__":
    gmsh.initialize([], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        run(Path("/work"))
    finally:
        gmsh.finalize()
