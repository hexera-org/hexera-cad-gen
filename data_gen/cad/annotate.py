"""Isolated exporter: validate nominal construction and read the actual annotated file."""

from pathlib import Path

import gmsh

from .. import flange
from ..inspect import geometry_checks, import_step, shape_facts, verdict
from ..program import build
from ..recheck import stable_step
from ..strict import key, loads
from . import attachment as wire
from . import integrity, language, walls
from .brep import graph
from .construction import construction, edit_effects, resolve
from .history import setting


def _verify_setting(row, facts, before, trace):
    actual = setting(row["values"], facts, extended="inertia_mm5" in row)
    if key(actual) != key(row):
        raise ValueError("inconsistent setting measurements")
    _, checks = geometry_checks(facts, row["bounds"], {}, before)
    if (
        not all(s["effective"] for s in trace)
        or verdict(checks) != "pass"
        or walls.screen()["status"] != "pass"
    ):
        raise ValueError("invalid geometry after edit")


def _rebuild_edits(record, work, features):
    # Re-execute every non-nominal assignment, not just the scalar contrasts.
    # Reuse one disposable file so space is bounded independently of grid size.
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
        build(steps, trace)
        before = shape_facts()
        gmsh.write(str(path))
        facts = import_step(path)
        _verify_setting(row, facts, before, trace)
        for solution in solutions:
            features[solution["source_index"]]["solutions"].append(
                {"setting_index": setting_index, **solution}
            )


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
    if record["source"]["construction"] == "coordinated_carrier":
        # OCC numbers PRODUCT names in export order. Reproduce earlier writes
        # rather than ignoring product identity when comparing component bytes.
        from ..worker import measure

        for role, case in flange.assembly(record["source"]["values"]["od_mm"]).items():
            if role == record["role"]:
                break
            folder = work / role
            folder.mkdir()
            measure(case, folder)
            import_step(folder / "part.step")
    gmsh.clear()
    gmsh.model.add(
        "component"
        if record["source"]["construction"] == "catalog_recipe"
        else "candidate"
    )
    build(steps, trace)
    before = shape_facts()
    rebuilt = work / "rebuilt.step"
    gmsh.write(str(rebuilt))
    if stable_step(rebuilt.read_bytes()) != bare or key(trace) != key(
        record["operations"]
    ):
        raise ValueError("history does not reproduce STEP")
    facts = import_step(rebuilt)
    _verify_setting(record["tested_settings"][0], facts, before, trace)
    if key(facts) != key(record["measured_step"]):
        raise ValueError("inconsistent measurements")
    topology = graph(facts, steps)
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
    if key(import_step(output)) != key(facts) or key(graph(facts, steps)) != key(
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
