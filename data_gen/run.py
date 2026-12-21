"""One bounded, isolated invocation per CAD program and parameter assignment."""

import subprocess

from .isolation import ENV, kernel
from .ledger import durable as write
from .strict import loads


def attempt(case, root, timeout, *, preview=False):
    directory = root / case["id"]
    directory.mkdir(mode=0o700)
    payload = {k: case[k] for k in ("steps", "values", "spec")}
    for field in (
        "minimum_web_mm",
        "through_bores",
        "required_finishes",
        "required_arcs",
    ):
        if field in case:
            payload[field] = case[field]
    if preview:
        payload["preview"] = True
        for query in ("faces", "sections", "edges", "arcs"):
            if query in case:
                payload[query] = case[query]
    if "reference_steps" in case:
        payload["reference_steps"] = case["reference_steps"]
    write(directory / "case.json", payload)
    try:
        subprocess.run(
            kernel(directory, "worker"),
            check=True,
            timeout=timeout,
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return loads((directory / "report.json").read_bytes())
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"status": "unverified", "error": {"stage": "worker"}}
