"""Isolated exporter: validate nominal construction and read the actual annotated file."""

from pathlib import Path

import gmsh

from .. import flange
from ..inspect import import_step, shape_facts
from ..program import build
from ..recheck import stable_step
from ..strict import key, loads
from . import attachment as wire
from .brep import graph
from .construction import construction, edit_effects
from .history import setting


def run(work):
    step = (work / "input.step").read_bytes()
    source = work / "history.json"
    if source.exists():
        record = loads(source.read_bytes())
        bare = step
    else:
        bare, record = wire.extract(step)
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
    shape_facts()
    rebuilt = work / "rebuilt.step"
    gmsh.write(str(rebuilt))
    if stable_step(rebuilt.read_bytes()) != bare or key(trace) != key(
        record["operations"]
    ):
        raise ValueError("history does not reproduce STEP")
    facts = import_step(rebuilt)
    if key(facts) != key(record["measured_step"]) or key(
        setting(record["source"]["values"], facts)
    ) != key(record["tested_settings"][0]):
        raise ValueError("inconsistent measurements")
    record.update(
        construction_graph=features,
        edit_effects=edit_effects(record),
        brep=graph(facts, steps),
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
