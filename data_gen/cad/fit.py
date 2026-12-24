"""Pairwise static clash and minimum separation. No motion or load claims."""

import math
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import number
from ..strict import loads
from . import attachment, edits


def check(first, second, minimum):
    return check_bytes(edits._step(first), edits._step(second), minimum)


def check_bytes(first, second, minimum):
    """Measure the same immutable STEP bytes whose digests enter the audit."""
    if number(minimum) < 0:
        raise ValueError("negative clearance")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        hashes = []
        for name, raw in [("a", first), ("b", second)]:
            if not isinstance(raw, bytes) or not 0 < len(raw) <= attachment.LIMIT:
                raise ValueError("invalid fit input")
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
    return {
        **result,
        "status": verdict(result, minimum),
        "minimum_mm": minimum,
        "step_sha256": hashes,
        "manufacturing_qualified": False,
    }


def validate_distance(result):
    distance = result["distance_mm"]
    if (
        type(distance) not in (float, int)
        or not math.isfinite(distance)
        or distance < 0
        or not isinstance(result["nearest_mm"], list)
        or len(result["nearest_mm"]) != 2
        or not all(map(_point, result["nearest_mm"]))
        or not math.isclose(math.dist(*result["nearest_mm"]), distance, abs_tol=1e-6)
    ):
        raise ValueError("inconsistent fit distance")
    return distance


def verdict(result, minimum):
    distance = result["distance_mm"]
    overlap = result["overlap_mm3"]
    if overlap is None:
        if (
            set(result) != {"distance_mm", "overlap_mm3", "witness"}
            or distance is not None
        ):
            raise ValueError("inconsistent fallback evidence")
        proof = result["witness"]
        if proof is not None and not (
            isinstance(proof, dict)
            and set(proof) == {"witness_center_mm", "witness_width_mm", "witness_mm3"}
            and _point(proof["witness_center_mm"])
            and type(proof["witness_width_mm"]) in (float, int)
            and type(proof["witness_mm3"]) in (float, int)
            and proof["witness_width_mm"] > 0
            and proof["witness_mm3"] > 0
            and math.isclose(
                proof["witness_width_mm"] ** 3, proof["witness_mm3"], rel_tol=1e-7
            )
        ):
            raise ValueError("invalid clash witness")
        return "interference" if proof else "unverified"
    if (
        set(result) != {"distance_mm", "overlap_mm3", "nearest_mm"}
        or type(overlap) not in (float, int)
        or not math.isfinite(overlap)
        or overlap < 0
    ):
        raise ValueError("invalid fit evidence")
    validate_distance(result)
    if overlap > 0:
        return "interference"
    if distance <= 1e-6:
        return "contact_or_unresolved"
    return "insufficient_clearance" if distance < minimum else "clear"


def _point(point):
    return (
        isinstance(point, list)
        and len(point) == 3
        and all(type(v) in (float, int) and math.isfinite(v) for v in point)
    )
