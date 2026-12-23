"""Scripted pixel baseline for review_trials only. Not a general CAD reviewer."""

import json
import sys
import zlib

import numpy as np


def inspect(request):
    # These are the four public drawing requirements, not inferred dimensions.
    # Use an unoutlined, aligned detail so a dark rim cannot mask a through hole.
    brief = request["brief"]
    if brief.startswith("Round flange "):
        eye, center, width = [0, 0, 1], [17, 0, 4], 6
        kind = "disk"
    elif brief.startswith("L bracket "):
        eye, center, width = [0, -1, 0], [24, 23, 21], 10
        kind = "disk"
    elif brief.startswith("Fork "):
        eye, center, width = [0, 0, 1], [16, 33, 5], 12
        kind = "slot"
    elif brief.startswith("Vertical sleeve,"):
        eye, center, width = [1, 0, 0], [18, 0, 18], 8
        kind = "sleeve"
    else:
        return {"verdict": "unverified"}
    if request["can_request_view"]:
        return {
            "camera": {
                "direction": eye,
                "focus_mm": center,
                "mode": "depth",
                "edges": False,
                "detail": True,
                "zoom": 2,
            }
        }
    view = request["images"][1]
    n = view["side"]
    pitch = view["width_mm"] / n
    # Two pixel pitches allow for raster rounding on both boundaries.
    # This is a detection heuristic, never a tolerance certificate.
    resolution = 2 * pitch
    mid = n // 2
    # Internal encoder: single IDAT, RGB, unfiltered rows.
    png = bytes.fromhex(view["png_hex"])
    rows = np.frombuffer(zlib.decompress(png[41:-16]), dtype=np.uint8).reshape(
        n, 1 + n * 3
    )
    if rows[:, 0].any():
        return {"verdict": "unverified"}
    rgb = rows[:, 1:].reshape(n, n, 3)
    clear = (rgb == [245, 248, 252]).all(axis=2)
    x, y = mid, mid
    code = None
    if kind == "sleeve":
        # Along +X a cut reveals the opposite inside wall, not background.
        # Look for a deep interval on the upper and lower cross sections.
        offset = round(12 / pitch)
        band = round(8 / pitch)

        def recess(at):
            return int((rgb[at, mid - band : mid + band, 0] < 120).sum()) * pitch

        y = mid - offset
        size = recess(y)
        if recess(mid + offset) > 1:
            code = "misplaced"
            y = mid + offset
        elif size < 1:
            code = "missing"
        elif abs(size - width) > resolution:
            code = "wrong_size"
    else:
        if kind == "disk":
            # Restrict sampling to the wall or flange, excluding background
            # outside the stock and the large center bore of the flange.
            xx, yy = np.meshgrid(
                (np.arange(n) - mid) * pitch, (mid - np.arange(n)) * pitch
            )
            if eye[2]:
                radius = np.hypot(xx + 17, yy)
                roi = (xx > -9) & (radius < 23.5) & (abs(yy) < 11)
            else:
                roi = (abs(xx) < 20) & (abs(yy) < 9)
            ys, xs = np.where(clear & roi)
            if not len(xs):
                code = "missing" if eye[2] else "blocked"
            else:
                y = round(float(ys.mean()))
        else:
            xs = np.flatnonzero(clear[mid] & (abs(np.arange(n) - mid) * pitch < 15))
            if not len(xs):
                code = "blocked"
        if len(xs):
            x = round(float(xs.mean()))
            if np.hypot(x - mid, y - mid) * pitch > resolution:
                code = "misplaced"
            elif abs((np.ptp(xs) + 1) * pitch - width) > resolution:
                code = "wrong_size"
    if not code:
        return {"verdict": "no_issue_observed"}
    return {
        "verdict": "suspected",
        "code": code,
        "image": 1,
        "panel": "custom",
        "pixel": [x, y],
    }


if __name__ == "__main__":
    print(json.dumps(inspect(json.load(sys.stdin))))
