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
    args = parser.parse_args(argv)
    if args.command == "test":
        return subprocess.call(
            [sys.executable, "-B", "-m", "unittest", "discover"], cwd=ROOT
        )
    try:
        result = package.dispatch(
            args, Path(os.environ.get("DATA_GEN_CALLER", Path.cwd()))
        )
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"data-gen: CAD operation failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
