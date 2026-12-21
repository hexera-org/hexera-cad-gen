"""Construct portable, non-executable CAD histories from accepted designs only."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..strict import key, loads
from . import attachment as wire


def _worker(step, record=None):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "input.step").write_bytes(step)
        if record is not None:
            (work / "history.json").write_bytes(wire.encode(record))
        subprocess.run(
            kernel(work, "cad.annotate"),
            env=ENV,
            timeout=120,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return (work / "output.step").read_bytes()


def release(step, *, design_id, family, role, source, intent, facts, trace, settings):
    record = {
        "schema": wire.VERSION,
        "design_id": design_id,
        "family": family,
        "role": role,
        "units": wire.UNITS,
        "handedness": "right",
        "source": source,
        "intent": intent,
        "measured_step": facts,
        "operations": trace,
        "tested_settings": settings,
        "qualification": wire.QUALIFICATION,
        "geometry_step_sha256": wire.digest(step),
    }
    annotated = _worker(step, record)
    bare, recovered = wire.extract(annotated)
    if bare != step or any(key(recovered[k]) != key(v) for k, v in record.items()):
        raise ValueError("inconsistent worker attachment")
    return annotated, wire.sidecar(annotated)


def setting(values, facts, *, extended=True):
    return {
        "values": values,
        **({k: facts[k] for k in ("center_mm", "inertia_mm5")} if extended else {}),
        **{
            k: facts[k]
            for k in ("volume_mm3", "area_mm2", "bounds", "faces", "boundary_euler")
        },
    }


def session_history(step, program, settings, row, public):
    from .language import VERSION

    axes = public["parameters"]
    source = {
        "recipe": VERSION,
        "construction": "session",
        "program": program,
        "values": settings[0]["values"],
        "axes": axes,
    }
    intent = {
        "authored": public["brief"],
        "bounds": public["bounds"],
        "unknown": [
            "material_properties",
            "process_qualification",
            "service_conditions",
        ],
    }
    return release(
        step,
        design_id=key([VERSION, program, public]),
        family="session",
        role="model",
        source=source,
        intent=intent,
        facts=row["facts"],
        trace=row["trace"],
        settings=settings,
    )


def recover(path, *, replay=False):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > wire.LIMIT:
        raise ValueError("invalid STEP path")
    step = path.read_bytes()
    sidecar = wire.sidecar(step)
    adjacent = path.with_name(path.name + ".json")
    if adjacent.is_symlink() or (
        adjacent.exists()
        and (
            not adjacent.is_file()
            or adjacent.stat().st_size != len(sidecar)
            or adjacent.read_bytes() != sidecar
        )
    ):
        raise ValueError("companion metadata mismatch")
    result = loads(sidecar)
    if replay:
        if result["history"]["source"]["recipe"] in (
            "data-gen/cad/1",
            "data-gen/carrier/1",
        ):
            raise ValueError(
                "legacy generator removed; use revision 0c5209b for replay"
            )
        if _worker(step) != step:
            raise ValueError("construction replay mismatch")
    return result
