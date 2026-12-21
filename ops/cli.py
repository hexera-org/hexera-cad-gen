"""Generate, inspect and replay parametric CAD. Only cad-openai uses the network."""

import argparse
import json
import os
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
    args = parser.parse_args(argv)
    if args.command == "test":
        return subprocess.call(
            [sys.executable, "-B", "-m", "unittest", "discover"], cwd=ROOT
        )
    try:
        caller = Path(os.environ.get("DATA_GEN_CALLER", Path.cwd()))
        if args.command in ("cad-session", "cad-probe", "cad-openai"):
            from data_gen.cad.session import dispatch

            result = dispatch(args, caller)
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
        subprocess.SubprocessError,
    ) as exc:
        print(f"data-gen: CAD operation failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    if args.command == "cad-diff":
        return int(result["status"] != "pass")
    return int(
        args.command in ("cad-session", "cad-openai")
        and result["status"] != "passed_checks"
    )


if __name__ == "__main__":
    sys.exit(main())
