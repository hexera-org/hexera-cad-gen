"""Generate, inspect and benchmark CAD. Paid inference requires explicit opt-in."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from data_gen.cad import history
from data_gen.isolation import ROOT
from data_gen.strict import loads


def main(argv=None):
    parser = argparse.ArgumentParser(prog="data-gen", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    production = commands.add_parser(
        "production",
        help="build, check, visually review and package both flange drives offline",
    )
    production.add_argument(
        "--output",
        type=Path,
        help="new output directory; otherwise create a private run in artifacts",
    )
    commands.add_parser("test", help="run CAD regression tests")
    package = commands.add_parser(
        "cad-package-check", help="check a current production ZIP without extracting it"
    )
    package.add_argument("archive", type=Path)
    package.add_argument("--sha256", help="expected SHA-256 from an independent source")
    check_plate = commands.add_parser(
        "cad-plate-check",
        help="compare a supplied plate revision with an original Hexera plate in the installed frame",
    )
    check_plate.add_argument("nominal", type=Path)
    check_plate.add_argument("candidate", type=Path)
    check_plate.add_argument(
        "directory", type=Path, help="new private evidence directory"
    )
    check_plate.add_argument(
        "--encoder",
        action="store_true",
        help="also compare local frozen visual features",
    )
    review = commands.add_parser(
        "cad-review",
        help="pause and resume an operator-mediated visual review without network calls",
    )
    stages = review.add_subparsers(dest="operation", required=True)
    start = stages.add_parser("start")
    start.add_argument("task", type=Path)
    start.add_argument("program", type=Path)
    start.add_argument("directory", type=Path)
    start.add_argument("--repair-scope", type=Path)
    start.add_argument(
        "--review-variants",
        action="store_true",
        help="visually review nominal and up to two farthest-first public settings per revision",
    )
    stages.add_parser(
        "pending", help="recover the current ticket without rerunning CAD"
    ).add_argument("directory", type=Path)
    reply = stages.add_parser("reply")
    reply.add_argument("directory", type=Path)
    reply.add_argument("ticket")
    reply.add_argument("answer", type=Path)
    reply.add_argument(
        "--response",
        action="store_true",
        help="read a bound Astra response instead of a manual decision",
    )
    plan = commands.add_parser(
        "cad-plan",
        help="compile explicit engineering requirements, optionally measure a program",
    )
    plan.add_argument("public", type=Path)
    plan.add_argument(
        "--planner",
        type=Path,
        help="standalone offline Python translator for free-form briefs; proposal only",
    )
    packet = commands.add_parser(
        "cad-vision-packet",
        help="prepare an unsent Astra image request from a public brief and a STEP",
    )
    packet.add_argument("public", type=Path)
    packet.add_argument("step", type=Path)
    packet.add_argument("output", type=Path)
    packet.add_argument("--camera", help="optional single extra camera JSON")
    plan.add_argument(
        "--program", type=Path, help="JSON feature array to assess at every setting"
    )
    plan.add_argument(
        "--task-out",
        type=Path,
        help="write a complete plan as a new private session task",
    )
    product = commands.add_parser(
        "cad-product", help="build or replay a shared-dimension multi-component recipe"
    )
    product.add_argument("directory", type=Path)
    product.add_argument("recipe", type=Path)
    product.add_argument("--dimensions", type=Path)
    product.add_argument("--replay", action="store_true")
    escape = commands.add_parser(
        "cad-pin-escape",
        help="look for free axial escape of plain cylinders in an installed STEP",
    )
    escape.add_argument("assembly", type=Path)
    coupling = commands.add_parser(
        "cad-coupling",
        help="build and challenge an editable cross-pinned shaft assembly",
    )
    coupling.add_argument("directory", type=Path)
    coupling.add_argument("spec", type=Path)
    coupling.add_argument(
        "--flange",
        type=Path,
        help="mounting revision JSON: build both flanges and check installed M4 envelopes and tool paths",
    )
    coupling.add_argument("--replay", action="store_true")
    coupling.add_argument(
        "--size-lugs-25um",
        action="store_true",
        help="search within the supplied flange OD for a 25 µm relative position error; requires --relieved-rings",
    )
    coupling.add_argument(
        "--relieved-rings",
        action="store_true",
        help="4.4 mm ID custom bearing rings and compliant contact checks; requires deep face drive",
    )
    coupling.add_argument(
        "--face-drive",
        action="store_true",
        help="integral torque lugs and blind plate sockets; requires --strength; allows angular take-up",
    )
    coupling.add_argument(
        "--extended-grip",
        action="store_true",
        help="high-load 30 mm screw, spacers and annular plate; requires --deep-stack",
    )
    coupling.add_argument(
        "--strength",
        type=Path,
        help="explicit thread strength and settlement policy; requires --clamp",
    )
    coupling.add_argument(
        "--deep-stack",
        action="store_true",
        help="custom 22 mm screw and 5.2 mm nut; requires --strength",
    )
    coupling.add_argument(
        "--repair-clamp",
        action="store_true",
        help="keep the submitted design and test larger bolt patterns on preload failures only",
    )
    coupling.add_argument(
        "--clamp",
        type=Path,
        help="with --flange: add synthetic mating threads and screen preload using a policy JSON",
    )
    fit = commands.add_parser(
        "cad-fit",
        help="static interference and minimum clearance of two co-registered STEP solids",
    )
    fit.add_argument("first", type=Path)
    fit.add_argument("second", type=Path)
    fit.add_argument("--minimum-mm", type=float, required=True)
    cam = commands.add_parser(
        "cad-cam",
        help="check a bored circular cam and translating roller through a full revolution",
    )
    cam.add_argument("directory", type=Path)
    cam.add_argument("cam", type=Path)
    cam.add_argument("roller", type=Path)
    cam.add_argument("contract", type=Path)
    cam.add_argument("--replay", action="store_true")
    crank = commands.add_parser(
        "cad-crank",
        help="check coupled crank, connecting rod and slider motion against a stationary fixture",
    )
    for arg in ("directory", "crank", "rod", "slider", "fixture", "contract"):
        crank.add_argument(arg, type=Path)
    crank.add_argument("--replay", action="store_true")
    crank.add_argument(
        "--tight",
        action="store_true",
        help="use pivot interpolation for a tighter full-cycle displacement bound",
    )
    assembly = commands.add_parser(
        "cad-assembly",
        help="replay sessions and check static fit, straight insertion or fixed-axis rotation",
    )
    assembly.add_argument("directory", type=Path)
    assembly.add_argument(
        "--part", nargs=2, metavar=("NAME", "SESSION"), action="append", required=True
    )
    assembly.add_argument("--minimum-mm", type=float, required=True)
    assembly.add_argument(
        "--journals",
        type=Path,
        action="append",
        help="JSON list of installed shaft/bore engagement contracts",
    )
    motion = assembly.add_mutually_exclusive_group()
    motion.add_argument(
        "--insert",
        nargs=4,
        metavar=("PART", "DX", "DY", "DZ"),
        action="append",
        help="translate one part from this starting offset in mm to its STEP pose",
    )
    motion.add_argument(
        "--rotate",
        nargs=8,
        action="append",
        metavar=("PART", "PX", "PY", "PZ", "AX", "AY", "AZ", "DEG"),
        help="rotate one part from a signed starting angle to its STEP pose about a world-space pivot and axis",
    )
    assembly.add_argument("--replace", nargs=2, metavar=("NAME", "NEW_SESSION"))
    assembly.add_argument("--repair-scope", type=Path)
    assembly.add_argument(
        "--section",
        nargs=4,
        type=float,
        metavar=("X", "Y", "Z", "WIDTH"),
        action="append",
    )
    assembly.add_argument(
        "--replay",
        action="store_true",
        help="verify an existing audit against the supplied sessions",
    )
    paired = commands.add_parser(
        "cad-section-diff", help="local material-change sections in a common frame"
    )
    paired.add_argument("before", type=Path)
    paired.add_argument("after", type=Path)
    paired.add_argument("image", type=Path)
    recipe = commands.add_parser(
        "cad-recipe", help="private opt-in editable recipe store, separate from corpus"
    )
    store = recipe.add_subparsers(dest="operation", required=True)
    for operation in ("init", "save", "list", "reuse"):
        action = store.add_parser(operation)
        action.add_argument("store", type=Path)
        if operation == "save":
            action.add_argument("session", type=Path)
            action.add_argument("--allow-source", action="store_true", required=True)
        if operation == "reuse":
            action.add_argument("identity")
            action.add_argument("task", type=Path)
            action.add_argument("directory", type=Path)
    view = commands.add_parser("cad-view", help="render a STEP file in isolation")
    view.add_argument("step", type=Path)
    view.add_argument("image", type=Path)
    view.add_argument("--camera", default="{}", help="JSON camera options")
    audit = commands.add_parser(
        "cad-defect-audit", help="blind screen of a trusted external fixture campaign"
    )
    audit.add_argument("manifest", type=Path)
    audit.add_argument("directory", type=Path)
    audit.add_argument(
        "--extended",
        action="store_true",
        help="prioritize enclosed shells and material walls; retain nearby hits separately",
    )
    bench = commands.add_parser(
        "cad-benchmark", help="freeze or run a blind external evaluation"
    )
    stages = bench.add_subparsers(dest="operation", required=True)
    freeze = stages.add_parser(
        "freeze", help="validate and pin a private suite and author"
    )
    freeze.add_argument("manifest", type=Path)
    freeze.add_argument("directory", type=Path)
    freeze.add_argument(
        "--adapter",
        type=Path,
        help="standalone offline Python author (zero-cent plans only)",
    )
    run = stages.add_parser("run", help="consume a frozen plan once")
    run.add_argument("directory", type=Path)
    run.add_argument("--freeze-id", required=True)
    run.add_argument("--approve-cents", type=int, default=0)
    run.add_argument("--send-public-design", action="store_true")
    probe = commands.add_parser(
        "cad-probe",
        help="measure a free-form CAD program and optional agent-selected gauges",
    )
    probe.add_argument("request", type=Path)
    probe.add_argument(
        "--sheet", type=Path, help="write requested STEP sections to a new PNG"
    )
    session = commands.add_parser(
        "cad-session", help="design from an empty program with an offline adapter"
    )
    session.add_argument("task", type=Path)
    session.add_argument("directory", type=Path)
    session.add_argument("--author", required=True)
    session.add_argument(
        "--repair-scope",
        type=Path,
        help="private edit policy for repairs after independent review",
    )
    session.add_argument(
        "--reviewer",
        type=Path,
        help="absolute path to a separate offline Python visual reviewer",
    )
    session.add_argument(
        "--require-visual-sample",
        action="store_true",
        help="require a current sampled nominal overview before offline submission",
    )
    session.add_argument(
        "--visual-feedback",
        action="store_true",
        help="enable camera requests on one offline task",
    )
    session.add_argument("--turns", type=int, default=10)
    live = commands.add_parser(
        "cad-openai", help="one paid OpenAI design session (explicit opt-in)"
    )
    live.add_argument("task", type=Path)
    live.add_argument("directory", type=Path)
    live.add_argument("--turns", type=int, default=6, choices=range(2, 9))
    live.add_argument("--approve-cents", type=int, required=True)
    live.add_argument("--send-public-design", action="store_true", required=True)
    live.add_argument(
        "--send-sections",
        action="store_true",
        help="also send agent-requested preview sections as an image",
    )
    for command in (session, live):
        command.add_argument(
            "--billet-milling",
            action="store_true",
            help="with --from-goal, require single-billet intent and hidden tool-access witnesses",
        )
        command.add_argument(
            "--explore-from",
            type=Path,
            help="use a sparse geometry category from a private corpus for goal planning only",
        )
        command.add_argument(
            "--candidates",
            type=int,
            choices=range(1, 5),
            default=1,
            help="independent starts on one brief, sharing the total turn budget",
        )
        command.add_argument(
            "--from-goal",
            action="store_true",
            help="read plain-text goal instead of task JSON; reserve two turns for a new brief and blind gauges",
        )
    session.add_argument(
        "--command",
        dest="adapter_argv",
        nargs=argparse.REMAINDER,
        required=True,
        help="offline adapter executable and arguments; must be last",
    )
    diff = commands.add_parser(
        "cad-diff", help="measure added and removed material between STEP solids"
    )
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    diff.add_argument("--policy", default="{}", help="JSON edit policy")
    read = commands.add_parser(
        "cad-history", help="recover the history embedded in a STEP file"
    )
    read.add_argument("step", type=Path)
    read.add_argument(
        "--replay", action="store_true", help="rebuild and verify each recorded setting"
    )
    read.add_argument(
        "--probe", action="store_true", help="emit editable cad-probe input"
    )
    read.add_argument("--parameters", help="JSON overrides for --probe")
    corpus = commands.add_parser(
        "cad-corpus", help="index verified session geometry and screen across runs"
    )
    actions = corpus.add_subparsers(dest="operation", required=True)
    for action in (
        "init",
        "add",
        "stats",
        "show",
        "related",
        "neighbors",
        "compare",
        "audit",
    ):
        sub = actions.add_parser(action)
        sub.add_argument("corpus", type=Path)
        if action == "add":
            sub.add_argument("session", type=Path)
        elif action == "audit":
            sub.add_argument("--pair-limit", type=int, default=8)
        elif action in ("show", "related", "neighbors", "compare"):
            sub.add_argument("identity")
            if action == "neighbors":
                sub.add_argument("--setting", type=int, default=0)
            elif action == "compare":
                sub.add_argument("other")
    args = parser.parse_args(argv)
    if args.command == "test":
        return subprocess.call(
            [sys.executable, "-B", "-m", "unittest", "discover"], cwd=ROOT
        )
    try:
        caller = Path(os.environ.get("DATA_GEN_CALLER", Path.cwd()))
        if args.command == "production":
            from . import production

            result = production.run(
                caller, caller / args.output if args.output else None
            )
        elif args.command == "cad-package-check":
            from . import package_audit

            result = package_audit.run(caller / args.archive, args.sha256)
        elif args.command == "cad-plate-check":
            from . import plate_check

            result = plate_check.run(
                caller / args.nominal,
                caller / args.candidate,
                caller / args.directory,
                encoder=args.encoder,
            )
        elif args.command == "cad-review":
            from data_gen.cad import handoff

            directory = caller / args.directory
            if args.operation == "pending":
                result = handoff.pending(directory)
            elif args.operation == "start":
                result = handoff.start(
                    directory,
                    _input(caller / args.task),
                    _input(caller / args.program),
                    _input(caller / args.repair_scope) if args.repair_scope else None,
                    review_variants=args.review_variants,
                )
            else:
                result = handoff.resume(
                    directory,
                    args.ticket,
                    _input(caller / args.answer),
                    api=args.response,
                )
        elif args.command == "cad-vision-packet":
            from data_gen.cad import astra

            body, result = astra.packet(
                _input(caller / args.public),
                caller / args.step,
                camera=loads(args.camera) if args.camera else None,
            )
            with os.fdopen(
                os.open(
                    caller / args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                ),
                "w",
            ) as stream:
                json.dump(body, stream, allow_nan=False)
        elif args.command == "cad-section-diff":
            from data_gen.cad.paired import compare

            result, image = compare(caller / args.before, caller / args.after)
            with (caller / args.image).open("xb") as stream:
                stream.write(image)
        elif args.command == "cad-crank":
            from data_gen.cad import crank

            result = crank.run(
                caller / args.directory,
                [caller / getattr(args, k) for k in crank.PARTS],
                _input(caller / args.contract),
                replay=args.replay,
                tight=args.tight,
            )
        elif args.command == "cad-pin-escape":
            from data_gen.cad import pin_escape

            result = pin_escape.inspect(caller / args.assembly)
        elif args.command == "cad-coupling":
            from . import coupling_job

            if args.clamp is not None and args.flange is None:
                parser.error("--clamp requires --flange")
            if args.repair_clamp and args.clamp is None:
                parser.error("--repair-clamp requires --clamp and --flange")
            if args.deep_stack and args.strength is None:
                parser.error("--deep-stack requires --strength")
            if args.face_drive and args.strength is None:
                parser.error("--face-drive requires --strength")
            if args.relieved_rings and not (args.face_drive and args.deep_stack):
                parser.error("--relieved-rings requires --face-drive and --deep-stack")
            if args.size_lugs_25um and not args.relieved_rings:
                parser.error("--size-lugs-25um requires --relieved-rings")
            if args.extended_grip and not args.deep_stack:
                parser.error("--extended-grip requires --deep-stack")
            if args.strength is not None and (args.clamp is None or args.repair_clamp):
                parser.error("--strength requires --clamp, without --repair-clamp")
            if args.flange is not None:
                from . import flange_job

                build = flange_job.repair if args.repair_clamp else flange_job.run
                options = (
                    {}
                    if args.strength is None
                    else {
                        "strength": _input(caller / args.strength),
                        "deep": args.deep_stack,
                        "extended": args.extended_grip,
                        "lugs": args.face_drive,
                        "relieved": args.relieved_rings,
                        "tolerant": args.size_lugs_25um,
                    }
                )
                result = build(
                    caller / args.directory,
                    _input(caller / args.spec),
                    _input(caller / args.flange),
                    policy=_input(caller / args.clamp)
                    if args.clamp is not None
                    else None,
                    replay=args.replay,
                    **options,
                )
            else:
                result = coupling_job.run(
                    caller / args.directory,
                    _input(caller / args.spec),
                    replay=args.replay,
                )
        elif args.command == "cad-product":
            from data_gen.cad import product

            result = product.run(
                caller / args.directory,
                _input(caller / args.recipe),
                overrides=_input(caller / args.dimensions) if args.dimensions else None,
                replay=args.replay,
            )
        elif args.command == "cad-cam":
            from data_gen.cad.cam import run as check_cam

            result = check_cam(
                caller / args.directory,
                caller / args.cam,
                caller / args.roller,
                _input(caller / args.contract),
                replay=args.replay,
            )
        elif args.command == "cad-assembly":
            from data_gen.cad import assembly

            insertion = None
            rotation = None
            journals = None
            if args.journals is not None:
                (source,) = args.journals
                journals = _input(caller / source)
                if not isinstance(journals, list):
                    raise ValueError("expected journal list")
            if args.rotate is not None:
                (start,) = args.rotate
                rotation = (
                    start[0],
                    list(map(float, start[1:4])),
                    list(map(float, start[4:7])),
                    float(start[7]),
                )
            if args.insert is not None:
                (start,) = args.insert
                insertion = (start[0], [float(v) for v in start[1:]])
            result = assembly.run(
                caller / args.directory,
                [(name, caller / path) for name, path in args.part],
                args.minimum_mm,
                replace=(args.replace[0], caller / args.replace[1])
                if args.replace
                else None,
                scope=_input(caller / args.repair_scope) if args.repair_scope else None,
                sections=args.section or [],
                insertion=insertion,
                rotation=rotation,
                journals=journals,
                replay=args.replay,
            )
        elif args.command == "cad-fit":
            from data_gen.cad.fit import check

            result = check(caller / args.first, caller / args.second, args.minimum_mm)
        elif args.command == "cad-plan":
            from data_gen.cad import planning

            public = _input(caller / args.public)
            if args.planner is not None:
                from data_gen.cad.critic import Reviewer

                if args.task_out is not None or args.program is not None:
                    raise ValueError("review a translated proposal before compiling it")
                planner = Reviewer(args.planner, caller / args.public, [])
                result = planning.translate(
                    public, lambda stage, request: planner({"stage": stage, **request})
                )
                result["adapter_sha256"] = planner.digest
            else:
                result = (
                    planning.plan(public)
                    if args.program is None
                    else planning.assess(public, _input(caller / args.program))
                )
            if args.task_out and not result["unresolved"]:
                target = caller / args.task_out
                task = {
                    "schema": "data-gen/task/1",
                    "public": public,
                    "private": result["checks"],
                }
                raw = json.dumps(task, allow_nan=False).encode()
                if len(raw) > 65536:
                    raise ValueError("oversized task")
                with os.fdopen(
                    os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
                ) as stream:
                    stream.write(raw)
        elif args.command == "cad-recipe":
            from data_gen.cad import recipes

            root = caller / args.store
            if args.operation == "init":
                root.mkdir(mode=0o700)
                result = {"schema": recipes.SCHEMA}
            elif args.operation == "save":
                result = recipes.save(
                    root, caller / args.session, allow_source=args.allow_source
                )
            elif args.operation == "list":
                result = recipes.catalog(root)
            else:
                result = recipes.reuse(
                    root,
                    args.identity,
                    _input(caller / args.task),
                    caller / args.directory,
                )
        elif args.command == "cad-view":
            from data_gen.cad import viewport

            options = viewport.camera(loads(args.camera))
            result, image = viewport.inspect(caller / args.step, options)
            with (caller / args.image).open("xb") as stream:
                stream.write(image)
        elif args.command == "cad-defect-audit":
            from data_gen.cad import defect_audit

            result = defect_audit.run(
                caller / args.manifest, caller / args.directory, extended=args.extended
            )
        elif args.command in ("cad-session", "cad-probe", "cad-openai"):
            from data_gen.cad.session import dispatch

            result = dispatch(args, caller)
        elif args.command == "cad-benchmark":
            from data_gen.cad import benchmark, holdout

            root = caller / args.directory
            if args.operation == "freeze":
                result = holdout.freeze(
                    caller / args.manifest,
                    root,
                    caller / args.adapter if args.adapter else None,
                )
            else:
                result = benchmark.run(
                    root, args.freeze_id, args.approve_cents, args.send_public_design
                )
        elif args.command == "cad-corpus":
            from data_gen.cad import corpus as index

            root = caller / args.corpus
            if args.operation == "init":
                result = index.initialize(root)
            elif args.operation == "add":
                result = index.add(root, caller / args.session)
            elif args.operation == "stats":
                result = index.stats(root)
            elif args.operation == "audit":
                result = index.audit(root, args.pair_limit)
            elif args.operation == "related":
                result = index.related(root, args.identity)
            elif args.operation == "neighbors":
                result = index.neighbors(root, args.identity, args.setting)
            elif args.operation == "compare":
                result = index.compare(root, args.identity, args.other)
            else:
                result = index.lookup(root, args.identity)
        elif args.command == "cad-diff":
            from data_gen.cad.edits import compare_files

            result = compare_files(
                caller / args.before, caller / args.after, loads(args.policy)
            )
        else:
            if args.parameters is not None and not args.probe:
                raise ValueError("parameter edits require --probe")
            result = history.recover(caller / args.step, replay=args.replay)
            if args.probe:
                from data_gen.cad.construction import probe as recover_probe

                result = recover_probe(
                    result["history"],
                    loads(args.parameters) if args.parameters is not None else {},
                )
    except (
        ValueError,
        TypeError,
        OSError,
        RuntimeError,
        sqlite3.Error,
        KeyError,
        IndexError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"data-gen: CAD operation failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    if args.command == "production":
        return int(result["status"] != "review_package_created")
    if args.command == "cad-plate-check":
        return {"no_measured_material_change": 0, "changed": 2, "unverified": 3}[
            result["status"]
        ]
    if args.command == "cad-pin-escape":
        return 2 if result["free_both_ways"] else 3
    if args.command == "cad-coupling":
        return int(result["status"] != "screen_pass")
    if args.command == "cad-review":
        return int(
            result["status"]
            not in ("awaiting_author", "awaiting_reviewer", "passed_checks")
        )
    if args.command == "cad-cam":
        return int(result["status"] != "verified_contact")
    if args.command in ("cad-fit", "cad-assembly", "cad-crank"):
        return int(result["status"] != "clear")
    if args.command == "cad-plan":
        return int(result["status"] not in ("planned", "sampled"))
    if args.command == "cad-recipe" and args.operation == "reuse":
        return int(result["status"] != "passed_checks")
    if args.command == "cad-benchmark" and args.operation == "run":
        return int(result["status"] != "complete")
    if args.command == "cad-diff":
        return int(result["status"] != "pass")
    return int(
        args.command in ("cad-session", "cad-openai")
        and result["status"] != "passed_checks"
    )


def _input(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 65536:
        raise ValueError("invalid JSON input")
    return loads(path.read_bytes())


if __name__ == "__main__":
    sys.exit(main())
