"""STEP dimensional exchange and post-machining pocket evidence."""

from data_gen.cad import attachment, critic, edits, process_plan, step_dimensions

from .production_metadata import write
from .strength_study import read
from .vehicle_checks import require


def run(folder, nominal):
    machine = process_plan.plan(nominal)
    write(folder / "machining.json", machine)
    for part in ("hub", "plate"):
        raw = critic._artifact(folder, part + ".step")
        radius = nominal["process"]["request"][part + "_radius"]
        annotated, meta = step_dimensions.annotate(raw, part, radius)
        # Reimport both files in the existing isolated symmetric-difference worker.
        comparison = edits.compare(raw, annotated, {})
        require(
            comparison["status"] == "pass"
            and comparison["symmetric_difference_mm3"] == 0,
            "geometry changed during dimension export",
        )
        meta["geometry_check"] = comparison
        (folder / (part + "-pmi.step")).write_bytes(annotated)
        write(folder / (part + "-pmi.step.json"), meta)
    return verify(folder, nominal)


def verify(folder, nominal):
    machine = read(folder, "machining.json")
    require(machine == process_plan.plan(nominal), "changed machining evidence")
    counts = {}
    for part in ("hub", "plate"):
        raw = critic._artifact(folder, part + ".step")
        copy = critic._artifact(folder, part + "-pmi.step")
        expected, meta = step_dimensions.annotate(
            raw, part, nominal["process"]["request"][part + "_radius"]
        )
        saved = read(folder, part + "-pmi.step.json")
        check = saved.pop("geometry_check")
        require(
            copy == expected
            and meta == saved
            and attachment.digest(copy) == saved["step_sha256"] == check["after_sha256"]
            and check["before_sha256"] == saved["source_sha256"]
            and check["status"] == "pass"
            and check["symmetric_difference_mm3"] == 0,
            "changed PMI",
        )
        counts[part] = len(meta["dimensions"])
    return {
        "dimensions": counts,
        "pockets": len(machine["features"]),
        "remaining_mm3": sum(
            f["finished"]["remaining_mm3"] for f in machine["features"]
        ),
        "cam_qualified": False,
    }
