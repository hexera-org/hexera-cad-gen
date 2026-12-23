"""Small, shuffled plate diagnostic. Freeze both prediction sets before scoring."""

import argparse
import json
import secrets
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import session, viewport
from data_gen.cad.slices import png
from data_gen.run import write
from data_gen.strict import loads

LABELS = ("correct", "missing", "mirrored", "oversized", "rear", "extra")
BRIEF = (
    "40 x 24 x 6 mm solid plate. Exactly one top recess, 8 x 8 mm, depth 0.02 mm, "
    "center (10,12) from lower left in the top view. Underside flat. Classify: "
    "correct, missing (no recess), mirrored (right instead of left), oversized (12 x 12), "
    "rear (underside instead of top), extra (both left and right on top). "
    "Grid in row-major order. Bottom view reverses horizontal direction."
)


def plate(label):
    program = [{"id": "plate", "op": "add", "shape": ["box", 0, 0, 0, 40, 24, 6]}]
    size = 12 if label == "oversized" else 8
    z = -0.98 if label == "rear" else 5.98
    centers = {"missing": [], "mirrored": [30], "extra": [10, 30]}.get(label, [10])
    for i, x in enumerate(centers):
        program.append(
            {
                "id": f"pocket{i}",
                "op": "cut",
                "shape": ["box", x - size / 2, 12 - size / 2, z, size, size, 1],
            }
        )
    return program


def generate(folder):
    folder.mkdir(mode=0o700)
    labels = list(LABELS) * 2
    secrets.SystemRandom().shuffle(labels)
    views = {"studio": [], "depth": [], "underside": []}
    for label in labels:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = session.measure(plate(label), [0, 0, 0, 40, 24, 6], {}, [], root)
            if result["status"] != "pass":
                raise ValueError("invalid trial geometry")
            digest = None
            for name, panels in views.items():
                query = {
                    "direction": [0, 0, -1 if name == "underside" else 1],
                    "mode": "studio" if name == "studio" else "depth",
                    "edges": True,
                }
                report, image = viewport.inspect(
                    root / "preview/part.step", query, expected=digest
                )
                digest = report["step_sha256"]
                if not report["views"]["custom"]["visible_pixels"]:
                    raise ValueError("empty trial")
                # Only decode the internal, unfiltered single-IDAT encoder.
                import zlib

                rows = np.frombuffer(
                    zlib.decompress(image[41:-16]), dtype=np.uint8
                ).reshape(viewport.SIDE, -1)
                if rows[:, 0].any():
                    raise ValueError("unexpected PNG filter")
                panels.append(rows[:, 1:].reshape(viewport.SIDE, viewport.SIDE, 3))
    nonce = secrets.token_hex(32)
    truth = {"labels": labels, "nonce": nonce}
    write(folder / "private.json", truth)
    commitment = sha256((folder / "private.json").read_bytes()).hexdigest()
    for name, panels in views.items():
        sheet = np.vstack([np.hstack(panels[i : i + 4]) for i in range(0, 12, 4)])
        (folder / f"{name}.png").write_bytes(png(sheet))
    write(folder / "brief.json", {"brief": BRIEF, "commitment": commitment})
    return {"brief": BRIEF, "commitment": commitment}


def score(folder):
    predictions = [
        loads((folder / f"{name}.json").read_bytes()) for name in ("first", "second")
    ]
    if any(
        not isinstance(p, list)
        or len(p) != 12
        or any(label not in (*LABELS, "uncertain") for label in p)
        for p in predictions
    ):
        raise ValueError("expected 12 classifications per round")
    raw = (folder / "private.json").read_bytes()
    if (
        sha256(raw).hexdigest()
        != loads((folder / "brief.json").read_bytes())["commitment"]
    ):
        raise ValueError("changed trial labels")
    truth = loads(raw)["labels"]
    return [
        {
            "correct": sum(a == b for a, b in zip(p, truth, strict=True)),
            "uncertain": p.count("uncertain"),
            "incorrect_indices": [
                i for i, (a, b) in enumerate(zip(p, truth, strict=True)) if a != b
            ],
        }
        for p in predictions
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "score"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(
        json.dumps((generate if args.action == "generate" else score)(args.directory))
    )


if __name__ == "__main__":
    main()
