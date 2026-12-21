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


def package_histories(files, design_id, construction):
    design, meta, report = (
        loads(files[name + ".json"]) for name in ("design", "metadata", "verification")
    )
    family = design["family"]
    roles = {}
    for filename in sorted(k for k in files if k.endswith(".step")):
        role = filename.removesuffix(".step")
        source = {"recipe": design["recipe"], "construction": construction}
        if construction == "catalog_recipe":
            row = report["nominal"]
            facts, trace = row["step"], row["operations"]
            source.update(
                program=design["features"],
                values=design["parameters"],
                ranges=design["requirements"]["ranges"],
            )
            settings = [setting(source["values"], facts)] + [
                setting({**source["values"], **r["edit"]}, r["step"])
                for r in report["regenerations"]
            ]
            intent = {
                k: v
                for k, v in meta.items()
                if k not in ("measured_step", "units", "handedness")
            }
            intent["rules"] = row["rules"]
        elif construction == "bounded_feature_program":
            row = report["grid"][0]
            facts, trace = row["facts"], row["trace"]
            source.update(
                program=design["program"],
                values=row["parameters"],
                axes=design["parameters"],
                brief_id=design["brief_id"],
            )
            settings = [setting(r["parameters"], r["facts"]) for r in report["grid"]]
            intent = {
                k: v for k, v in meta.items() if k not in ("measured_step", "units")
            }
        elif construction == "coordinated_carrier":
            row = report["components"][role]
            facts, trace = row["facts"], row["trace"]
            source.update(
                program=design["features"][role],
                values={"od_mm": design["od_mm"]},
                ranges={"od_mm": [28, 34, 34]},
            )
            settings = [setting(source["values"], facts)]
            intent = {
                "frame": meta["frame"],
                "authored": meta["authored_roles"][role],
                "unknown": meta["unknown"],
                "assembly_interfaces": [r for r in meta["interfaces"] if role in r[:2]],
                "measured_fit": meta["measured_fit"],
                "rims_xy_z_radius_mm": meta["measured_rims_xy_z_radius_mm"][role],
            }
        else:
            raise ValueError("unknown construction")
        step, sidecar = release(
            files[filename],
            design_id=design_id,
            family=family,
            role=role,
            source=source,
            intent=intent,
            facts=facts,
            trace=trace,
            settings=settings,
        )
        files[filename] = step
        files[filename + ".json"] = sidecar
        roles[filename] = filename + ".json"
        if "step_sha256" in row:
            row["geometry_step_sha256"] = row["step_sha256"]
            row["step_sha256"] = wire.digest(step)
    return roles, report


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
    if replay and _worker(step) != step:
        raise ValueError("construction replay mismatch")
    return loads(sidecar)
