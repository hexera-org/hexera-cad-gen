"""Deterministic CAD exchange, clean reconstruction and CLI entry points."""

import json
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..recheck import stable_step
from ..strict import key, loads
from . import VERSION, history


def encode(obj):
    return (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def build(family, parameters):
    from .catalog import CATALOG, design

    tree, selectors, _, _ = design(family, parameters)
    job = {"family": family, "parameters": parameters}
    with TemporaryDirectory() as temp:
        work = Path(temp)
        (work / "job.json").write_bytes(encode(job))
        subprocess.run(
            kernel(work, "cad.worker"),
            env=ENV,
            check=True,
            timeout=60,
            stdout=subprocess.DEVNULL,
        )
        report = loads((work / "report.json").read_bytes())
        views = (work / "views.svg").read_bytes()
        extra = (
            {"section.svg": (work / "section.svg").read_bytes()}
            if family == "housing"
            else {}
        )
        step = stable_step((work / "model.step").read_bytes())
    brief = CATALOG[family]
    metadata = {
        "units": "mm",
        "handedness": "right",
        "authored": {k: brief[k] for k in ("purpose", "frame", "context")},
        "proposed": {k: brief[k] for k in ("material", "process")},
        "unknown": [
            "service_conditions",
            "tolerances",
            "mating_part_dimensions",
            "material_properties",
        ],
        "selectors": selectors,
        "measured_step": report["nominal"]["step"],
        "measured_regions": report["nominal"]["interfaces"],
    }
    files = {
        **extra,
        "model.step": step,
        "views.svg": views,
        "metadata.json": encode(metadata),
        "design.json": encode(
            dict(**job, recipe=VERSION, requirements=brief, features=tree)
        ),
        "verification.json": encode(report),
    }
    return seal(files, VERSION, job, "catalog_recipe")


def seal(files, version, job, construction):
    design_id = key([version, job])
    histories, report = history.package_histories(files, design_id, construction)
    files["verification.json"] = encode(report)
    if any(len(data) > 4_000_000 for data in files.values()):
        raise ValueError("package member exceeds replay limit")
    manifest = {
        "schema": version,
        "design_id": design_id,
        "histories": histories,
        "family": job["family"],
        "construction": construction,
        "qualification": "sampled_cad_checks_only",
        "sha256": {name: sha256(data).hexdigest() for name, data in files.items()},
    }
    files["manifest.json"] = encode(manifest)
    return files


def publish(root, files):
    root.mkdir(mode=0o700, exist_ok=False)
    # Manifest is the completion marker; never overwrite a prior attempt.
    for name in sorted(files, key=lambda name: name == "manifest.json"):
        with (root / name).open("xb") as stream:
            stream.write(files[name])
    return loads(files["manifest.json"])["design_id"]


def verify(root, *, handoff=False):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid package directory")
    paths = {p.name: p for p in root.iterdir()}
    if "design.json" not in paths or any(
        p.is_symlink() or not p.is_file() or p.stat().st_size > 4_000_000
        for p in paths.values()
    ):
        raise ValueError("invalid package member")
    source = loads(paths["design.json"].read_bytes())
    if not isinstance(source, dict) or "recipe" not in source:
        raise ValueError("invalid design")
    from .exchange import ASSEMBLY, PROGRAM, assembly, program_files, quality_summary

    if source["recipe"] == ASSEMBLY:
        expected = assembly(source.get("od_mm"))
    elif source["recipe"] == PROGRAM:
        expected = program_files(source.get("brief_id"), source.get("program"))
    elif source["recipe"] == VERSION:
        expected = build(source.get("family"), source.get("parameters"))
    else:
        raise ValueError("unknown CAD recipe")
    if paths.keys() != expected.keys() or any(
        paths[name].read_bytes() != data for name, data in expected.items()
    ):
        raise ValueError("replay mismatch")
    evidence = {}
    if handoff:
        if source["recipe"] != PROGRAM:
            raise ValueError("unsupported handoff")
        step = expected["model.step"]
        evidence = {
            "handoff_schema": "data-gen/handoff/1",
            "handoff": inspect_handoff(source["brief_id"], step),
            "step_sha256": sha256(step).hexdigest(),
            "scope": "nominal_step_only",
            "brief_id": source["brief_id"],
        }
    return {
        **evidence,
        "verified": True,
        **(
            {"quality": quality_summary(expected)}
            if source["recipe"] == PROGRAM
            else {}
        ),
        "design_id": loads(expected["manifest.json"])["design_id"],
    }


def inspect_handoff(brief, step):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "model.step").write_bytes(step)
        (work / "job.json").write_bytes(encode({"brief": brief}))
        subprocess.run(
            kernel(work, "cad.handoff"),
            timeout=30,
            check=True,
            env=ENV,
            stdout=subprocess.DEVNULL,
        )
        result = loads((work / "result.json").read_bytes())
        if "rejected" in result:
            raise ValueError(result["rejected"])
        return result


def _archived_brief(name):
    # Validate only on the archive path. Starting a design must not enumerate
    # reference programs or require an installed catalog.
    from .exchange import ALL_BRIEFS

    if name not in ALL_BRIEFS:
        raise ValueError("unknown archived brief")
    return name


def _catalog_family(name):
    from .catalog import CATALOG

    if name not in CATALOG:
        raise ValueError("unknown catalog family")
    return name


def register(commands):
    import argparse

    diff = commands.add_parser(
        "cad-diff",
        help="measure material added and removed between two single-solid STEP files",
    )
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    diff.add_argument(
        "--policy", default="{}", help="JSON windows, mode and minimum_change_mm3"
    )

    read = commands.add_parser(
        "cad-history", help="recover the history embedded in a data-gen STEP"
    )
    read.add_argument("step", type=Path)
    read.add_argument(
        "--replay",
        action="store_true",
        help="also rebuild and compare geometry and history in isolation",
    )
    read.add_argument(
        "--probe",
        action="store_true",
        help="emit editable cad-probe input instead of the full record",
    )
    read.add_argument("--parameters", help="JSON overrides for --probe")

    author = commands.add_parser(
        "cad-author", help="run an isolated offline full-program adapter"
    )
    author.add_argument("brief", type=_archived_brief, metavar="BRIEF")
    author.add_argument("directory", type=Path)
    author.add_argument("--author", required=True)
    author.add_argument(
        "--command", dest="adapter_argv", nargs=argparse.REMAINDER, required=True
    )

    carrier = commands.add_parser(
        "cad-carrier", help="rebuild the four-component bearing carrier"
    )
    carrier.add_argument("directory", type=Path)
    carrier.add_argument("--od", type=int, choices=range(28, 35), default=34)
    program = commands.add_parser(
        "cad-program", help="verify a complete feature program against a fixed brief"
    )
    program.add_argument("brief", type=_archived_brief, metavar="BRIEF")
    program.add_argument("directory", type=Path)
    program.add_argument(
        "--proposal",
        type=Path,
        help="JSON object containing program; defaults to reference",
    )
    commands.add_parser("cad-list", help="list component briefs and parameter ranges")
    build_parser = commands.add_parser(
        "cad-build", help="rebuild one catalog component"
    )
    build_parser.add_argument("family", type=_catalog_family)
    build_parser.add_argument("directory", type=Path)
    build_parser.add_argument(
        "--parameters", default="{}", help="JSON integer overrides"
    )
    for name, help_text in [
        ("cad-library", "replay archived regression fixtures, not generated designs"),
        ("cad-verify", "reconstruct and check a CAD package"),
        (
            "cad-handoff",
            "replay and inspect manifold ports or rectangular tube/channel walls",
        ),
        ("cad-collection", "generate one reference per family"),
    ]:
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument("directory", type=Path)
        if name == "cad-library":
            parser.add_argument(
                "--include-sections",
                action="store_true",
                help="also export V28 sectional configurations",
            )
    commands.add_parser("cad-briefs", help="list program briefs and section dimensions")
    commands.add_parser(
        "cad-inventory", help="audit reference sources and operation counts"
    )


def dispatch(args, caller):
    if args.command == "cad-diff":
        from .edits import compare_files

        return compare_files(
            caller / args.before, caller / args.after, loads(args.policy)
        )
    if args.command == "cad-history":
        result = history.recover(caller / args.step, replay=args.replay)
        if args.probe:
            from .construction import probe

            return probe(
                result["history"],
                loads(args.parameters) if args.parameters is not None else {},
            )
        if args.parameters is not None:
            raise ValueError("parameter edits require --probe")
        return result
    if args.command == "cad-inventory":
        from .exchange import inventory

        return inventory()
    if args.command == "cad-briefs":
        from .exchange import BRIEFS, sections

        return {
            "programs": sorted(BRIEFS),
            "sections": {k: sections.dimensions(k) for k in sections.CONFIGS},
        }
    if args.command == "cad-list":
        from .catalog import CATALOG

        return CATALOG
    root = caller / args.directory
    if args.command == "cad-library":
        from .exchange import library

        return library(root, include_sections=args.include_sections)
    if args.command == "cad-author":
        from ..author import adapter
        from .exchange import author_package

        return author_package(
            args.brief,
            root,
            lambda req: adapter(args.adapter_argv, req, 120),
            args.author,
        )
    if args.command == "cad-verify":
        return verify(root)
    if args.command == "cad-handoff":
        return verify(root, handoff=True)
    if args.command == "cad-carrier":
        from .exchange import assembly

        return {"design_id": publish(root, assembly(args.od))}
    if args.command == "cad-program":
        from .exchange import program_files, proposal, quality_summary

        path = caller / args.proposal if args.proposal else None
        files = program_files(args.brief, proposal(args.brief, path))
        return {"quality": quality_summary(files), "design_id": publish(root, files)}
    if args.command == "cad-build":
        from .catalog import defaults

        overrides = loads(args.parameters)
        if not isinstance(overrides, dict):
            raise ValueError("expected object")
        files = build(args.family, defaults(args.family) | overrides)
        return {"design_id": publish(root, files)}
    if args.command != "cad-collection":
        raise ValueError("unknown CAD command")
    from .agent import collection

    return collection(root)
