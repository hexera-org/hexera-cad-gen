"""Apply the two existing single-bore heads without fitting to three-port data."""

import numpy as np

from data_gen.cad import port_worker
from data_gen.strict import key

from . import bore_benchmark, port_detail, port_witness
from .production_metadata import HOLD, write
from .strength_study import read
from .vehicle_checks import require


def patches(image):
    # Find mouth centers and widths on each strip's upper edge, not from
    # known design coordinates or the solid-gauge answers. Resample into
    # the existing classifier's 30 mm field and nominal 6 mm height frame.
    require(image.shape == (280, 280, 3), "invalid transfer panel")
    pitch = port_worker.FIELD / 280
    delta = (np.arange(192) + 0.5 - 96) * 30 / 192
    strips = []
    for plane in range(len(port_worker.PLANES)):
        start = (port_worker.MARGIN + plane * port_worker.STRIP) // 2
        strip = image[start : start + port_worker.STRIP // 2]
        blue = strip[:, :, 0] < 145
        top = np.flatnonzero(blue.any(axis=1))
        require(len(top) > 3, "missing rim")
        walls = port_witness.spans(blue[top[0] + 2])
        require(len(walls) == 4, "unresolved port mouths")
        # The model uses rows 84:121. Do not borrow pixels from adjacent planes.
        # The old field is centered at Z=4; a 6 mm stock midplane is
        # 1 mm below that (positive image Y). Subtract that displacement.
        y = np.floor(len(strip) / 2 + (delta - 1) / pitch).astype(int)
        valid = (y >= 0) & (y < len(strip))
        require(valid[84:121].all(), "insufficient physical coverage")
        parts = []
        for j in range(3):
            a, b = walls[j][1], walls[j + 1][0]
            axis = (a + b) / 2
            x = np.floor(axis + delta / pitch).astype(int)
            mask = (x >= 0) & (x < 280)
            patch = np.full((192, 192, 3), 248, dtype=np.uint8)
            patch[np.ix_(valid, mask)] = strip[np.ix_(y[valid], x[mask])]
            radius = (b - a) * pitch / 2
            parts.append(
                {
                    "axis_px": axis,
                    "half_width_mm": radius,
                    "features": bore_benchmark.features(patch, radius).tolist(),
                }
            )
        strips.append(parts)
    require(
        all(
            abs(row[j]["axis_px"] - strips[1][j]["axis_px"]) <= 2
            for row in strips
            for j in range(3)
        ),
        "port registration mismatch",
    )
    return strips


def predict(strips, weights):
    matrix = np.array([[p["features"] for p in row] for row in strips])
    require(
        matrix.shape == (3, 3, 6)
        and np.isfinite(matrix).all()
        and np.shape(weights) == (6,)
        and np.isfinite(weights).all(),
        "invalid transfer inputs",
    )
    logits = matrix @ weights

    def choose(scores):
        return port_detail.decision(["yes" if x >= 0 else "no" for x in scores])

    return {
        "logits": logits.tolist(),
        "central": choose(logits[1]),
        "sweep": choose(logits.max(axis=0)),
    }


def run(package, benchmark, search, *, verify=False):
    from . import port_search

    folder = package / "PortSearch"
    images = port_search.corpus(folder, search["rows"])
    features = {digest: patches(rgb) for digest, rgb in images.items()}
    heads = {}
    for name in ("ridge", "adapted"):
        weights = benchmark["models"][name]["weights"]
        predictions = {
            digest: predict(strips, weights) for digest, strips in features.items()
        }
        heads[name] = {"weights_id": key(weights), "predictions": predictions}
    # Only after predictions are frozen do we read the reference labels.
    labels = [port_search.truth(r) for r in search["rows"]]
    for head in heads.values():
        for mode in ("central", "sweep"):
            answers = [head["predictions"][r["sha256"]][mode] for r in search["rows"]]
            head[mode] = port_search.score(labels, answers)
    result = {
        "schema": "hexera/port-transfer/1",
        "benchmark_id": key(benchmark),
        "features": features,
        "heads": heads,
        "scope": "Development transfer of frozen single-bore weights; image-derived axes, fixed scale, no retraining. Not Ministral or clearance proof.",
        **HOLD,
    }
    if verify:
        require(
            result == read(folder, "transfer.json"), "changed port transfer evidence"
        )
    else:
        write(folder / "transfer.json", result)
    return result
