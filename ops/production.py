"""One offline production run: self-contained DR02 builds, checks and visual handoff."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from zipfile import ZIP_DEFLATED, ZipFile

from data_gen.cad import (
    attachment,
    clamp,
    coupling,
    face_drive,
    fastener,
    flange_joint,
    recipes,
)
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import design_review
from . import design_revision as dr
from .strength_study import read
from .vehicle_checks import require


def inputs():
    # Source dimensions only; no dependency on historical workspaces, API keys
    # or previous reviewer decisions. Reuse the actual revision build/checks.
    source = read(ROOT / "examples", "production.json")
    require(source.keys() == dr.PROFILES.keys(), "missing production family")
    jobs = {}
    prior = {}
    pairs = {}
    for family, config in source.items():
        dims = config["dimensions"]
        shaft, torque, axial, pcd = config["load"]
        coupling.validate(dims, shaft, pcd)
        edit = {k: dims[k] for k in ("thick", "holes", "flange")}
        edit.update(plate=config["plate"], phase=config["phase"])
        hardware = flange_joint.hardware(
            dims,
            edit,
            shaft,
            pcd,
            deep=True,
            extended=config["extended"],
            relieved=True,
        )
        pattern, stack, recipe = hardware
        face_drive.features(recipe, "plate", relieved=True, profile=dr.PROFILES[family])
        projection = (
            recipe["dimensions"]["length"]
            - fastener.plan(pattern, stack)["grip_mm"]
            - stack.nut
        )
        for height in ("nominal", "short"):
            name = f"{family}-{height}"
            pairs[name] = clamp.pair_for(
                {"hardware_recipe": recipe, "stations": [{"projection_mm": projection}]}
            )
            jobs[name] = (config["load"], dims, edit, hardware, None)
            prior[name] = {
                "inputs": {"torque_nm": torque, "axial_n": axial},
                "plate": {"od": dims["flange"], "pcd": pcd, "count": dims["holes"]},
            }
    return source, jobs, pairs, {"cases": prior}


def save(path, value):
    path.write_bytes(attachment.encode(value))


def archive(root):
    package = root / "review"
    files = sorted(p for p in package.rglob("*") if p.is_file())
    hashes = {
        p.relative_to(package).as_posix(): attachment.digest(p.read_bytes())
        for p in files
    }
    (package / "SHA256SUMS").write_text(
        "".join(f"{h}  {k}\n" for k, h in hashes.items())
    )
    with ZipFile(
        root / "pending.zip", "x", compression=ZIP_DEFLATED, compresslevel=4
    ) as z:
        for path in files:
            z.write(path, path.relative_to(package))
        z.write(package / "SHA256SUMS", "SHA256SUMS")
    with ZipFile(root / "pending.zip") as z:
        require(
            all(attachment.digest(z.read(k)) == h for k, h in hashes.items()),
            "package changed",
        )
    out = root / "Hexera.zip"
    (root / "pending.zip").rename(out)
    return str(out.resolve())


def publish(root, latest):
    """Atomically point to a verified run, never replace ordinary user files."""
    target = root / "review"
    if latest.is_symlink():
        previous = latest.resolve()
        require(
            previous.parent.parent == root.parent.resolve()
            and previous.name == "review"
            and previous.parent.name.startswith("production-"),
            "unmanaged output link",
        )
    elif latest.exists():
        raise ValueError("output shortcut already exists")
    with TemporaryDirectory(dir=latest.parent) as tmp:
        link = Path(tmp) / "latest"
        link.symlink_to(
            os.path.relpath(target, latest.parent), target_is_directory=True
        )
        link.replace(latest)


def finish(root, checks, visual, latest=None):
    from . import assembly_vision, production_metadata

    package = root / "review"
    save(package / "visual.json", visual)
    conflicts = assembly_vision.report(package, checks, visual)
    production_metadata.export(root / "build", package)
    out = Path(archive(root))
    (package / "Hexera.zip").hardlink_to(out)
    location = package
    if latest is not None and visual["status"] == "reviewed":
        publish(root, latest)
        location = latest
    return {
        "package": str(out.resolve()),
        "metadata": str(location / "metadata.json"),
        "open": str(location / "index.html"),
        "visual_conflicts": len(conflicts),
    }


def run(caller, output=None):
    if output is None:
        base = caller / "artifacts"
        base.mkdir(mode=0o700, exist_ok=True)
        if base.is_symlink():
            raise ValueError("invalid output parent")
        root = Path(mkdtemp(dir=base, prefix="production-"))
    else:
        root = output
        root.mkdir(mode=0o700)
    recipes.private(root)
    result = {
        "directory": str(root.resolve()),
        "status": "incomplete",
        "release": "HOLD",
        "manufacturing_qualified": False,
    }

    def stage(name):
        result["stage"] = name
        save(root / "status.json", result)
        print(f"[production] {name}", file=sys.stderr, flush=True)

    try:
        stage("build")
        source, jobs, pairs, targets = inputs()
        study = root / "build"
        built = dr.build_jobs(study, jobs, pairs.__getitem__, key(source))
        stage("engineering and visual inspection")
        from . import assembly_vision

        package = root / "review"
        package.mkdir(mode=0o700)
        save(package / "inputs.json", source)
        with ThreadPoolExecutor(max_workers=1) as pool:
            vision = pool.submit(assembly_vision.run, study, package)
            checks = design_review.inspect_jobs(
                study, built["study_id"], targets, None, key(source)
            )
            save(package / "engineering.json", checks)
            visual = vision.result()
        stage("package")
        result.update(
            **finish(
                root,
                checks,
                visual,
                caller / "Hexera-Output" if output is None else None,
            ),
            visual=visual["status"],
            study_id=built["study_id"],
        )
        if visual["status"] == "reviewed":
            result["status"] = "review_package_created"
        else:
            result["reason"] = visual["reason"]
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        result["reason"] = f"{type(exc).__name__}: {str(exc)[:180]}"
    save(root / "status.json", result)
    return result
