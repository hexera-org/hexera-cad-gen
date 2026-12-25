"""Falsify positive retention on a neutral assembly STEP, without design history."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..strict import key, loads
from . import attachment, critic, fit, journal


def inspect(path):
    raw = critic._artifact(path.parent, path.name, 32 * 1024**2)
    request = {"sha256": attachment.digest(raw), "allowance_mm": 0.01}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        subprocess.run(
            kernel(work, "cad.pin_escape_worker", attachment.encode(request).decode()),
            env=ENV,
            check=True,
            timeout=90,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result = loads(critic._artifact(work, "escape.json"))
    if result["request_id"] != key(request) or not 2 <= result["solids"] <= 24:
        raise ValueError("unbound escape analysis")
    free = []
    for row in result["candidates"]:
        journal.validate_walls([row["wall"]])
        pairs = row["pairs"]
        if set(pairs) != {str(k) for k in range(result["solids"]) if k != row["index"]}:
            raise ValueError("missing pin obstruction test")
        if all(fit.verdict(v, 0) == "clear" for v in pairs.values()):
            free.append(
                {
                    "index": row["index"],
                    "axis": row["wall"]["axis"],
                    "rims_mm": row["wall"]["rims_mm"],
                    "diameter_mm": 2 * row["wall"]["radius_mm"],
                    "min_gauge_gap_mm": min(v["distance_mm"] for v in pairs.values()),
                }
            )
    return {
        "status": "free_axial_escape" if free else "inconclusive",
        "assembly_sha256": request["sha256"],
        "solids": result["solids"],
        "candidates": len(result["candidates"]),
        "free_both_ways": free,
        "allowance_mm": request["allowance_mm"],
        "manufacturing_qualified": False,
    }
