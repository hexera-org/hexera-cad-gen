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
    commands.add_parser("test", help="run CAD regression tests")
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
        if args.command == "cad-view":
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
    if args.command == "cad-benchmark" and args.operation == "run":
        return int(result["status"] != "complete")
    if args.command == "cad-diff":
        return int(result["status"] != "pass")
    return int(
        args.command in ("cad-session", "cad-openai")
        and result["status"] != "passed_checks"
    )


if __name__ == "__main__":
    sys.exit(main())
