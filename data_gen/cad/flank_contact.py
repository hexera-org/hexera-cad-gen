"""Bracket first rigid thread contact at fixed bearing planes, not tightening torque."""

import math
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from . import attachment, clamp, critic, thread


def bracket(pair):
    # The relief is radial. A quarter pitch spans the full flank depth.
    slope = 4 * pair.depth
    margin = 2 * pair.profile_error() + 0.001
    a, b = (pair.relief - margin) / slope, (pair.relief + margin) / slope
    if not 0 < a < b < 0.25:
        raise ValueError("unresolved flank take-up")
    return {
        "clear_deg": 360 * a,
        "interfering_deg": 360 * b,
        "ideal_deg": 360 * pair.relief / slope,
        "ideal_axial_equivalent_mm": pair.pitch * pair.relief / slope,
    }


def witness(pair, sign, angle):
    # The same azimuth must sample one flank in the bolt frame and
    # the adjacent point on that flank in the rotated nut's local frame.
    z = pair.projection + pair.nut / 2
    phase = sign * (-0.25 + angle / 720)
    theta = math.tau * (phase + pair.hand * z / pair.pitch)
    radius = pair.major - pair.depth / 2 + pair.relief / 2

    def point(t):
        return [radius * math.cos(t), radius * math.sin(t), z]

    return [point(theta), point(theta - sign * math.radians(angle))]


def check(folder, joint, sha256):
    pair = clamp.pair_for(joint)
    bounds = bracket(pair)
    raw = critic._artifact(folder, "assembly.step", 32 * 1024**2)
    if attachment.digest(raw) != sha256:
        raise ValueError("changed contact assembly")
    origins = [
        [*station["xy_mm"], joint["members"][f"bolt_{i}"]["bounds"][2]]
        for i, station in enumerate(joint["stations"])
    ]
    probes = {
        str(sign): {
            k: witness(pair, sign, bounds[k]) for k in ("clear_deg", "interfering_deg")
        }
        for sign in (-1, 1)
    }
    request = {
        "sha256": sha256,
        "dimensions": asdict(pair),
        "origins": origins,
        "probes": probes,
    }
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(raw)
        data = thread._worker(work, "cad.flank_contact_worker", request, "contact.json")
    expected = {
        str(sign): {"clear_deg": [0, 0], "interfering_deg": [1, 1]} for sign in (-1, 1)
    }
    if data["stations"] != [expected] * len(origins):
        raise ValueError("unconfirmed contact bracket")
    return {
        **bounds,
        "sha256": sha256,
        "measurements": data,
        "manufacturing_qualified": False,
        "release": "HOLD",
    }
