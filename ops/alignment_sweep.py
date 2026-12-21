"""Challenge STEP registration with random poses, scales and asymmetric holes."""

import argparse
import json
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import corpus, fingerprints, session
from ops.sketch_sweep import cases


def _part(folder, base, normal, u, v, w, h, depth, bounds, alter):
    folder.mkdir()
    r = min(w, h) * 0.11
    center = base + 0.2 * w * u - 0.16 * h * v
    outline = [
        "profile3d",
        *base.tolist(),
        depth,
        *normal.tolist(),
        *u.tolist(),
        4,
        -w / 2,
        -h / 2,
        w / 2,
        -h / 2,
        w / 2,
        h / 2,
        -w / 2,
        h / 2,
    ]
    axis = normal * (depth + 2)
    hole = [
        "cylinder",
        *(center - normal).tolist(),
        *axis.tolist(),
        r * (1.08 if alter else 1),
    ]
    program = [
        {"id": "solid", "op": "add", "shape": outline},
        {"id": "passage", "op": "cut", "shape": hole},
    ]
    row = session.measure(program, bounds, {}, [], folder)
    if row["status"] != "pass":
        raise ValueError("unverified test shape")
    return (folder / "preview/part.step").read_bytes(), row["facts"]


def check(case):
    i, part, _, center, width, height, depth = case
    w, h, d = width + 7, height + 8, depth + 5
    scale = 0.55 + 1.8 * (i % 13) / 12
    n = np.array(part["shape"][5:8])
    hint = np.array(part["shape"][8:11])
    u = hint - (n @ hint) * n
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    half = (w * abs(u) + h * abs(v) + d * abs(n)) * scale / 2
    alter = i % 2 == 1
    try:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            x, y, z = np.eye(3)
            first, a = _part(
                root / "a",
                np.zeros(3),
                z,
                x,
                y,
                w,
                h,
                d,
                [-w / 2, -h / 2, 0, w / 2, h / 2, d],
                False,
            )
            second, b = _part(
                root / "b",
                center - n * scale * d / 2,
                n,
                u,
                v,
                w * scale,
                h * scale,
                d * scale,
                np.r_[center - half, center + half].tolist(),
                alter,
            )
            distance = max(
                abs(np.log(fingerprints.signature(a) / fingerprints.signature(b)))
            )
            result = corpus._alignment(first, second, a["volume_mm3"], b["volume_mm3"])
        if (
            distance > corpus.RADIUS
            or (
                not alter
                and (
                    result["iou"] < 0.999999
                    or not math.isclose(result["scale"], 1 / scale, rel_tol=1e-7)
                )
            )
            or (alter and result["symmetric_difference_mm3"] <= 1e-6)
        ):
            return {
                "case": i,
                "distance": float(distance),
                "iou": result["iou"],
                "residual": result["symmetric_difference_mm3"],
            }
    except (ValueError, subprocess.SubprocessError) as exc:
        return {"case": i, "error": type(exc).__name__}
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=43621)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    failures = [r for r in rows if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": len(rows), "unexpected": failures},
            allow_nan=False,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
