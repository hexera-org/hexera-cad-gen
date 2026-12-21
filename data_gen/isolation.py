"""Fail-closed Linux worker launcher. Only trusted runtimes belong on the allowlist."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/tmp",
    "OPENBLAS_NUM_THREADS": "1",
    "OMP_NUM_THREADS": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONNOUSERSITE": "1",
}


def sandbox(work, *, files=(), output_limit=134217728, cwd="/work"):
    args = [
        "/usr/bin/prlimit",
        "--as=4294967296",
        "--core=0",
        "--cpu=120",
        f"--fsize={output_limit}",
        "--nofile=128",
        "--",
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--ro-bind",
        "/etc/ld.so.cache",
        "/etc/ld.so.cache",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        "67108864",
        "--tmpfs",
        "/tmp",
    ]
    # A uv venv may point at an alias for a versioned interpreter tree.
    for prefix in sorted({sys.base_prefix, sys.prefix}):
        if not Path(prefix).is_relative_to("/usr"):
            args.extend(["--ro-bind", prefix, prefix])
    alias = Path(sys._base_executable).parents[1]
    if alias != Path(sys.base_prefix) and alias.resolve() == Path(sys.base_prefix):
        args.extend(["--symlink", sys.base_prefix, str(alias)])
    for src, dest in files:
        args.extend(["--ro-bind", str(src.resolve()), dest])
    if work is None:
        args.extend(["--size", "67108864", "--tmpfs", "/work"])
    else:
        args.extend(["--bind", str(work.resolve()), "/work"])
    return [*args, "--chdir", cwd]


def kernel(work, module, *arguments):
    files = [(ROOT / "data_gen", "/src/data_gen")]
    return [
        *sandbox(work, files=files, cwd="/src"),
        "--",
        os.path.normpath(sys.executable),
        "-B",
        "-m",
        "data_gen." + module,
        *arguments,
    ]
