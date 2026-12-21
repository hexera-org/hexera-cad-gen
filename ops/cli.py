"""Generate, inspect and replay parametric CAD offline."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from data_gen.cad import package
from data_gen.isolation import ROOT


def main(argv=None):
    parser = argparse.ArgumentParser(prog="data-gen", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("test", help="run CAD regression tests")
    package.register(commands)
    probe = commands.add_parser(
        "cad-probe",
        help="measure a free-form CAD program and optional agent-selected gauges",
    )
    probe.add_argument("request", type=Path)
    session = commands.add_parser(
        "cad-session", help="run a bounded offline design agent on an external task"
    )
    session.add_argument("task", type=Path)
    session.add_argument("directory", type=Path)
    session.add_argument("--author", required=True)
    session.add_argument("--turns", type=int, default=10)
    session.add_argument(
        "--command", dest="adapter_argv", nargs=argparse.REMAINDER, required=True
    )
    args = parser.parse_args(argv)
    if args.command == "test":
        return subprocess.call(
            [sys.executable, "-B", "-m", "unittest", "discover"], cwd=ROOT
        )
    try:
        caller = Path(os.environ.get("DATA_GEN_CALLER", Path.cwd()))
        if args.command in ("cad-session", "cad-probe"):
            from data_gen.cad.session import dispatch

            result = dispatch(args, caller)
        else:
            result = package.dispatch(args, caller)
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
    return int(args.command == "cad-session" and result["status"] != "passed_checks")


if __name__ == "__main__":
    sys.exit(main())
