"""One offline production run: self-contained DR02 builds, checks and visual handoff."""

import fcntl
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory, mkdtemp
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
    atomic(path, attachment.encode(value))


def atomic(path, raw):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(raw)
    Path(stream.name).replace(path)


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


def publish(root, latest, *, live=False):
    """Atomically point to a verified run, never replace ordinary user files."""
    target = root if live else root / "review"
    if latest.is_symlink():
        previous = latest.resolve()
        prior = previous if live else previous.parent
        require(
            prior.parent == root.parent.resolve()
            and (live or previous.name == "review")
            and prior.name.startswith("production-"),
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
    from . import assembly_vision, package_audit, production_metadata, production_panel

    package = root / "review"
    save(package / "visual.json", visual)
    conflicts = assembly_vision.report(package, checks, visual)
    production_metadata.export(root / "build", package)
    panel = production_panel.run(package, checks, visual)
    out = Path(archive(root))
    audit = package_audit.run(out)
    (package / "Hexera.zip").hardlink_to(out)
    location = package
    if latest is not None and visual["status"] == "reviewed":
        publish(root, latest)
        location = latest
    return {
        "package": str(out.resolve()),
        "package_sha256": audit["sha256"],
        "metadata": str(location / "metadata.json"),
        "open": str(location / "index.html"),
        "visual_conflicts": len(conflicts),
        "visual_controls_passed": visual.get("paired_controls_passed"),
        "perception_controls_passed": visual.get("perception", {}).get("passed_pairs"),
        "review_roles": list(panel["roles"]),
        "findings": str(location / "reviews.json"),
    }


def run(caller, output=None):
    if output is not None:
        output.mkdir(mode=0o700)
        return execute(output, None)
    # A launcher invoked from the parent workspace must not replace its alias.
    home = ROOT if caller.resolve() == ROOT.parent else caller.resolve()
    base = home / "artifacts"
    base.mkdir(mode=0o700, exist_ok=True)
    if base.is_symlink():
        raise ValueError("invalid output parent")
    lock = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(
                f"production already running; see {home / 'Hexera-Run'}"
            ) from exc
        return execute(Path(mkdtemp(dir=base, prefix="production-")), home)
    finally:
        os.close(lock)


def progress(root, result, source):
    running = result["status"] == "running"
    result["updated_utc"] = datetime.now(timezone.utc).isoformat()
    ready = result["status"] == "review_package_created"
    msg = (
        "Current package completed; not a release."
        if ready
        else "NOT PUBLISHED. Hexera-Output may show an older run."
    )
    result["notice"] = msg
    links = '<a href="metadata.json">Run metadata and inputs</a> · <a href="status.json">Status</a>'
    if "drafts" in result:
        links += "<h3>Generated CAD · not approved</h3>"
        for label, draft in result["drafts"].items():
            links += f'<p>{label}: <a href="{draft["cad"]}">STEP</a> · <a href="{draft["metadata"]}">Installed geometry</a> · <a href="{draft["recipe"]}">Dimensions</a></p>'
    if (root / "review/metadata.json").is_file():
        links += ' · <a href="review/metadata.json">CAD metadata</a> · <a href="review/index.html">Review</a>'
    refresh = '<meta http-equiv="refresh" content="5">' if running else ""
    page = f"""<!doctype html><meta charset="utf-8">{refresh}<title>Hexera production</title>
    <style>body{{font:18px/1.5 system-ui;max-width:760px;margin:6% auto;padding:2em}}b{{color:#972c13}}</style>
    <h1>Hexera · {escape(result["status"])}</h1><b>HOLD · {msg}</b>
    <p>{escape(result["stage"])} · {escape(root.name)}</p><p>{escape(result.get("reason", ""))}</p>
    <p>{links}</p><small>Last update: {result["updated_utc"]}. An interrupted run may stop updating.</small>"""
    save(root / "metadata.json", {**result, "inputs": source, "schema": "hexera/run/1"})
    atomic(root / "index.html", page.encode())
    save(root / "status.json", result)


def execute(root, home):
    recipes.private(root)
    source = {}
    result = {
        "directory": str(root.resolve()),
        "status": "running",
        "stage": "starting",
        "run_id": root.name,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "published": False,
        "run_metadata": str((root / "metadata.json").resolve()),
        "release": "HOLD",
        "manufacturing_qualified": False,
    }

    def stage(name):
        result["stage"] = name
        progress(root, result, source)
        print(f"[production] {name}", file=sys.stderr, flush=True)

    try:
        stage("validate inputs")
        if home:
            publish(root, home / "Hexera-Run", live=True)
        source, jobs, pairs, targets = inputs()
        stage("build")
        print(
            f"[production] live: {(home / 'Hexera-Run' if home else root) / 'index.html'} · {root}",
            file=sys.stderr,
            flush=True,
        )
        study = root / "build"
        built = dr.build_jobs(study, jobs, pairs.__getitem__, key(source))
        from . import assembly_vision

        result["study_id"] = built["study_id"]
        result["drafts"] = {}
        for family, label in assembly_vision.FAMILIES.items():
            name = family + "-nominal"
            path = f"build/threaded/nominal/{name}-installed/"
            result["drafts"][label] = {
                "cad": path + "assembly.step",
                "metadata": path + "installation.json",
                "recipe": f"build/{name}/recipe.json",
            }
        stage("engineering and visual inspection")
        package = root / "review"
        package.mkdir(mode=0o700)
        save(package / "inputs.json", source)
        with ThreadPoolExecutor(max_workers=1) as pool:
            vision = pool.submit(
                assembly_vision.run, study, package, extended=True, progress=stage
            )
            checks = design_review.inspect_jobs(
                study, built["study_id"], targets, None, key(source)
            )
            save(package / "engineering.json", checks)
            visual = vision.result()
        stage("bounded correction and fresh STEP reinspection")
        from . import (
            assembly_contact,
            counterexamples,
            service_revision,
            shop_review,
            taper_probe,
            taper_study,
        )

        for family, label in assembly_vision.FAMILIES.items():
            name = family + "-nominal"
            dims = read(study / name, "recipe.json")["dimensions"]
            service_revision.regenerate(
                package / label, dims, checks["cases"][name]["corners"]["nominal"]
            )
            stage("stock simulation and semantic STEP: " + label)
            shop_review.run(
                package / label, checks["cases"][name]["corners"]["nominal"]
            )
            stage("service removal and backlash counterexamples: " + label)
            challenge = counterexamples.run(
                package / label,
                checks["cases"][name]["corners"]["nominal"],
                dims["shaft"],
            )
            stage("quarantined taper seating experiment: " + label)
            taper_study.run(
                package / label,
                dims,
                checks["cases"][name]["corners"]["nominal"],
                visual["cases"][family]["members"],
                challenge,
            )
            stage("taper shaft surface and volume countercheck: " + label)
            taper_probe.run(package / label)
            stage("whole assembly contact: " + label)
            info = {
                "hardware": read(study / (name + "-installed"), "joint.json")[
                    "hardware_recipe"
                ]["dimensions"],
                "load": source[family]["load"],
                "dimensions": dims,
            }
            response = assembly_contact.screen(
                package / label,
                visual["cases"][family],
                checks["cases"][name]["corners"]["nominal"],
                info,
            )
            checks.setdefault("assembly_contact_ids", {})[family] = key(response)
        save(package / "engineering.json", checks)
        from . import investigation, review_evidence

        stage("reviewer context and interface graph")
        inquiry = investigation.run(package, checks, visual, stage)
        stage("section sweeps and revision regression checks")
        review_evidence.run(package, checks, visual, inquiry)
        from . import (
            bore_benchmark,
            plate_depth,
            plate_pilot,
            port_search,
            port_transfer,
            port_witness,
        )

        stage("family-disjoint STEP defect challenge")
        benchmark = bore_benchmark.run(package, visual, stage)
        stage("solid confirmation of visual false clears")
        port_witness.false_clears(package, benchmark)
        stage("three-port localization and STEP witnesses")
        search = port_search.run(package, visual["status"] == "reviewed", stage)
        port_transfer.run(package, benchmark, search)
        stage("quarantined production-plate inspection and recovery trials")
        plates = plate_pilot.run(package, visual, stage)
        stage("plate projection audit and orthogonal material differences")
        plate_depth.run(package, plates)
        stage("package")
        result.update(
            **finish(
                root,
                checks,
                visual,
                home / "Hexera-Output" if home else None,
            ),
            visual=visual["status"],
            study_id=built["study_id"],
        )
        if visual["status"] == "reviewed":
            result["status"] = "review_package_created"
            result["published"] = home is not None
        else:
            result["reason"] = visual["reason"]
    except (
        OSError,
        RuntimeError,
        ValueError,
        IndexError,
        TypeError,
        KeyError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        result["reason"] = f"{type(exc).__name__}: {str(exc)[:180]}"
    finally:
        if result["status"] == "running":
            result["status"] = "incomplete"
        progress(root, result, source)
    return result
