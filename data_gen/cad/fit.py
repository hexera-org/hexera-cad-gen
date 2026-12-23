"""Pairwise static clash and minimum separation. No motion or load claims."""

import math
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import number
from ..strict import loads
from . import edits


def check(first, second, minimum):
    if number(minimum) < 0:
        raise ValueError("negative clearance")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        hashes = []
        for name, source in [("a", first), ("b", second)]:
            raw = edits._step(source)
            hashes.append(sha256(raw).hexdigest())
            (root / f"{name}.step").write_bytes(raw)
        subprocess.run(
            kernel(root, "cad.fit_worker"),
            check=True,
            env=ENV,
            timeout=30,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        path = root / "fit.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            raise ValueError("missing fit evidence")
        result = loads(path.read_bytes())
    distance = result["distance_mm"]
    overlap = result["overlap_mm3"]
    if overlap is None:
        proof = result["witness"]
        if proof is not None and not (
            len(proof["witness_center_mm"]) == 3
            and all(map(math.isfinite, proof["witness_center_mm"]))
            and proof["witness_width_mm"] > 0
            and math.isclose(
                proof["witness_width_mm"] ** 3, proof["witness_mm3"], rel_tol=1e-7
            )
        ):
            raise ValueError("invalid clash witness")
        status = "interference" if proof else "unverified"
    elif not all(
        type(v) in (float, int) and math.isfinite(v) and v >= 0
        for v in (overlap, distance)
    ):
        raise ValueError("invalid fit evidence")
    elif overlap > 0:
        status = "interference"
    elif distance <= 1e-6:
        status = "contact_or_unresolved"
    elif distance < minimum:
        status = "insufficient_clearance"
    else:
        status = "clear"
    return {
        **result,
        "status": status,
        "minimum_mm": minimum,
        "step_sha256": hashes,
        "manufacturing_qualified": False,
    }
