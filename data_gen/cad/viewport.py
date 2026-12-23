"""Offline inspection of one STEP at a time. Advisory, never a release gate."""

import hashlib
import json
import math
import subprocess
import tempfile
from pathlib import Path

from ..isolation import ENV, kernel
from ..strict import loads

# Sample the optical axis even for centered plates thinner than one pixel.
SIDE = 321
VIEWS = {
    "front": [0, -1, 0],
    "right": [1, 0, 0],
    "top": [0, 0, 1],
    "iso": [1, -1, 1],
    "rear": [-1, 1, 1],
    "bottom": [0, 0, -1],
}


def camera(options):
    if not isinstance(options, dict) or options.keys() - {
        "direction",
        "focus_mm",
        "zoom",
        "edges",
    }:
        raise ValueError("invalid camera")

    def scalar(n):
        return type(n) in (int, float) and abs(n) <= 1e8

    for name in ("direction", "focus_mm"):
        if name in options:
            vec = options[name]
            if (
                not isinstance(vec, list)
                or len(vec) != 3
                or not all(map(scalar, vec))
                or (name == "direction" and math.hypot(*vec) < 1e-6)
            ):
                raise ValueError("invalid camera vector")
    zoom = options.get("zoom", 1)
    if (
        not scalar(zoom)
        or not 0.25 <= zoom <= 32
        or type(options.get("edges", True)) is not bool
    ):
        raise ValueError("invalid zoom or overlay")
    return options


def inspect(step, options=None, *, expected=None):
    """No camera means topology scan only. No names, sibling files or labels mounted."""
    if options is not None:
        camera(options)
    if not step.is_file() or not 0 < step.stat().st_size <= 32 * 1024**2:
        raise ValueError("invalid STEP size")
    raw = step.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError("STEP digest mismatch")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "input.step").write_bytes(raw)
        try:
            subprocess.run(
                kernel(root, "cad.view_worker", json.dumps(options, allow_nan=False)),
                env=ENV,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=40,
            )
        except subprocess.SubprocessError as exc:
            raise ValueError("inspection unavailable") from exc
        path = root / "facts.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("invalid inspection result")
        report = loads(path.read_bytes())
        report["step_sha256"] = digest
        if options is None:
            return report, None
        import numpy as np

        from .slices import png

        shape = (SIDE, SIDE, 3) if "direction" in options else (SIDE * 2, SIDE * 3, 3)
        pixels = root / "sheet.rgb"
        if (
            pixels.is_symlink()
            or not pixels.is_file()
            or pixels.stat().st_size != math.prod(shape)
        ):
            raise ValueError("invalid raster")
        image = png(np.frombuffer(pixels.read_bytes(), dtype=np.uint8).reshape(shape))
        report["png_sha256"] = hashlib.sha256(image).hexdigest()
        return report, image
