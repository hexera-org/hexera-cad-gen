"""Compose the prior bellcrank and aileron with an original actuator and linkage."""

import argparse
import json
import math
from pathlib import Path

from data_gen.cad import attachment, critic, fourbar, product
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from . import motion_pilot


def frame(x, y, z):
    return {"offset_mm": [x, y, z], "axis": [0, 0, 1], "angle_deg": 0}


def build_recipe(campaign):
    drawing = motion_pilot.answers(campaign)["bellcrank"]
    if (
        key(drawing)
        != "fec66baac1cf71197e3438e2e3cc727a9ddf73e94518ff8d43c5054d6eeb3e29"
    ):
        raise ValueError("expected the reviewed control bellcrank")
    recipe = loads((ROOT / "examples/aileron.json").read_bytes())
    dims = recipe["dimensions"]
    del dims["down"], dims["up"]
    dims.update(
        drawing["dimensions"],
        horn=42,
        rod=148,
        drive_angle=25,
        drive_offset=17,
        drive_bore=5,
        drive_x=92,
        clevis_radius=2.8,
    )
    parts = recipe["parts"]
    # Extend the existing headed hinge pin through the outboard control horn.
    pin = parts[2]
    pin["installation"] = frame("$axis_x", 0, -28)
    pin["bounds"][-1] = "=span+32"
    pin["program"][0]["shape"][4] = "=span+32"
    pin["program"][2]["shape"][3] = "=span+29.2"
    pin["regions"][0]["shape"][4] = "=span+32"
    pin["regions"][2]["shape"][3] = "=span+29.2"
    arm = drawing["parts"][0]
    parts.append({**arm, "installation": frame("$drive_x", "=horn-36", -18)})
    layout = loads((ROOT / "examples/control-drive.json").read_bytes())
    parts.extend(layout["parts"])
    recipe["motion"] = layout["motion"]
    return recipe


def independent_angle(axes, theta):
    """Solve the study's open branch by bracketing rod-length error, not circle intersection."""
    a, b, c, d = axes

    def rotate(center, point, angle):
        x, y = point[0] - center[0], point[1] - center[1]
        return [
            center[0] + x * math.cos(angle) - y * math.sin(angle),
            center[1] + x * math.sin(angle) + y * math.cos(angle),
        ]

    q = rotate(a, b, theta)
    length = math.dist(b, c)

    def residual(phi):
        return math.dist(q, rotate(d, c, phi)) - length

    lo, hi = -math.pi / 4, math.pi / 4
    if not residual(lo) > 0 > residual(hi):
        raise ValueError("unbracketed control travel")
    for _ in range(48):
        mid = (lo + hi) / 2
        if residual(mid) > 0:
            lo = mid
        else:
            hi = mid
    if abs(residual(mid)) > 1e-8:
        raise ValueError("control residual")
    return mid


def review(folder, product_id):
    record = loads(critic._artifact(folder, "product.json"))
    if key(record) != product_id:
        raise ValueError("unbound control report")
    motion = record["motion"]
    metrics = motion["metrics"]
    axes = metrics["axes_mm"]
    samples = []
    max_error = 0
    for i in range(-250, 251):
        theta = math.radians(i / 10)
        actual = independent_angle(axes, theta)
        solved = fourbar.solve(metrics, theta)["rocker"]
        max_error = max(max_error, math.degrees(abs(solved - actual)))
        samples.append([i / 10, math.degrees(actual)])
    if max_error > 1e-6 or any(
        abs(row[1] - angle) > 1e-5
        for row, angle in zip(
            [samples[0], samples[-1]], motion["summary"]["output_deg"], strict=True
        )
    ):
        raise ValueError("independent travel mismatch")
    # Two nominally concentric holes can move apart by the sum of the
    # radial gaps before they pinch a free circular pin. For a fixed main
    # axis this chord subtends a one-sided angle 2 asin(gap/(2*radius)).
    offset = 0
    play = {}
    for pin in motion["contract"]["pivots"] + motion["contract"]["drive_pins"]:
        lands = motion["journals"][offset : offset + len(pin["bearings"])]
        offset += len(lands)
        if pin["shaft"] in ("dog", "dowel"):
            origin = axes[0 if pin["shaft"] == "dog" else 3]
            radius = math.dist(origin, lands[0]["shaft"]["rims_mm"][0][:2])
            gap = sum(row["nominal_gap_mm"] for row in lands)
            play[pin["shaft"]] = 4 * math.degrees(math.asin(gap / (2 * radius)))
    return {
        "input_output_deg": samples,
        "max_difference_deg": max_error,
        "isolated_reversal_deg": play,
    }


def run(campaign, folder, *, replay=False, alternate=False, extended=False):
    recipe = build_recipe(campaign)
    changes = {"horn": 38, "span": 300, "rod": 156, "drive_x": 84} if alternate else {}
    if extended:
        changes.update(drive_offset=34, drive_bore=3.5)
    result = product.run(folder, recipe, overrides=changes, replay=replay)
    audit = review(folder, result["product_id"])
    raw = attachment.encode(audit)
    if replay:
        if critic._artifact(folder, "travel.json") != raw:
            raise ValueError("changed independent control review")
    else:
        (folder / "travel.json").write_bytes(raw)
    return {
        **result,
        "travel_id": key(audit),
        "isolated_reversal_deg": audit["isolated_reversal_deg"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--alternate", action="store_true")
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(run(**vars(parser.parse_args()))))
