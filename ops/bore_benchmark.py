"""Family-disjoint STEP challenge and local inspection-head adaptation. No label access at inference."""

from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import (
    attachment,
    critic,
    fit,
    slices,
    thread,
)
from data_gen.cad import (
    holdout_worker as fixture,
)

from . import assembly_vision as av
from .production_metadata import write
from .vehicle_checks import require

TRAIN = fixture.FAMILIES[:4]
TEST = fixture.FAMILIES[4:]
PROMPT = "Vertical opening check. Does the central white passage stay clear through the blue part at the specified width? A: yes. B: blocked, narrow or off center. C: unclear."


def features(rgb, radius):
    # Fixed physical axis and requested gauge radius only, no target labels.
    require(rgb.shape == (192, 192, 3) and 1 < radius < 3, "invalid bore view")
    stock = np.any(rgb < 230, axis=2)
    y, x = np.indices(stock.shape)
    scale = 192 / 30
    active = (y >= 84) & (y <= 120)
    band = abs(x - 95.5) < (radius - 0.1) * scale
    roi = active & band
    fill = (stock & roi).sum(axis=1) / roi.sum(axis=1).clip(1)
    line = (stock & roi).sum(axis=0) / roi.sum(axis=0).clip(1)
    return np.array(
        [
            1.0,
            stock[roi].mean(),
            fill.max(),
            line.max(),
            stock[active & (abs(x - 95.5) < 2)].mean(),
            abs(stock[roi & (x < 96)].mean() - stock[roi & (x >= 96)].mean()),
        ]
    )


def train(x, y):
    require(len(x) == len(y) and set(y) == {0, 1}, "two classes required")
    target = np.where(y == 1, 1.0, -1.0)
    # A deliberately simple alternative model and a logistic fine-tune of its head.
    initial = np.linalg.solve(x.T @ x + np.eye(x.shape[1]) * 0.25, x.T @ target)
    w = initial.copy()
    for _ in range(160):
        prob = 1 / (1 + np.exp(-np.clip(x @ w, -60, 60)))
        w -= 0.75 * (x.T @ (prob - y) / len(y) + 0.002 * w)
    return {"ridge": initial.tolist(), "adapted": w.tolist()}


def score(actual, predictions):
    require(
        len(actual) == len(predictions)
        and set(actual) == {0, 1}
        and set(predictions) <= {0, 1, None},
        "bad benchmark",
    )
    rows = list(zip(actual, predictions, strict=True))
    return {
        "examples": len(rows),
        "correct": sum(a == p for a, p in rows),
        "false_clears": sum(a == 1 and p == 0 for a, p in rows),
        "false_alarms": sum(a == 0 and p == 1 for a, p in rows),
        "abstentions": sum(p is None for _, p in rows),
        "defect_recall": sum(a == p == 1 for a, p in rows) / sum(actual),
    }


def localize(rgb, radius):
    # A model-independent pixel witness. Ground truth comes from the injected
    # mutation, not the head's answer. No credit for a correct image label alone.
    y, x = np.indices(rgb.shape[:2])
    xx = (x - 95.5) * 30 / 192
    zz = 4 - (y - 95.5) * 30 / 192
    hits = (abs(xx) < radius - 0.1) & (zz > 0) & (zz < 6) & np.any(rgb < 230, axis=2)
    if not hits.any():
        return None
    # Return an occupied point nearest the mask centroid, not a centroid in air.
    points = np.column_stack([xx[hits], zz[hits]])
    return points[
        np.argmin(np.linalg.norm(points - points.mean(axis=0), axis=1))
    ].tolist()


def localization(rows, arrays):
    samples = []
    for r, rgb in zip(rows, arrays, strict=True):
        if r["family"] not in TEST:
            continue
        radius = r["required_radius_mm"]
        point = localize(rgb, radius)
        valid = False
        if point is not None:
            x, z = point
            valid = {
                "nominal": False,
                "blind": z < 1.3,
                "web": 2 < z < 2.7,
                "undersized": abs(x) > 0.7 * radius,
                "displaced": x < 0.5,
                "missing": True,
            }[r["mutation"]]
        samples.append(
            {"step_sha256": r["sha256"], "point_xz_mm": point, "inside_mutation": valid}
        )
    return {
        "scope": "Independent known-axis material-mask witness; not AI localization",
        "samples": samples,
        "located": sum(r["inside_mutation"] for r in samples),
        "defects": sum(r["defect"] for r in rows if r["family"] in TEST),
    }


def evaluate(rows, arrays):
    require(
        not set(TRAIN) & set(TEST)
        and [(r["family"], r["mutation"]) for r in rows]
        == [(f, d) for f in fixture.FAMILIES for d in fixture.DEFECTS],
        "invalid family split",
    )
    require(len({r["sha256"] for r in rows}) == len(rows), "duplicate STEP")
    train_hashes = {r["image_sha256"] for r in rows if r["family"] in TRAIN}
    require(
        not any(r["image_sha256"] in train_hashes for r in rows if r["family"] in TEST),
        "duplicate train/test raster",
    )
    x = np.stack(
        [
            features(im, r["required_radius_mm"])
            for im, r in zip(arrays, rows, strict=True)
        ]
    )
    mask = np.array([r["family"] in TRAIN for r in rows])
    y = np.array([int(r["defect"]) for r in rows])
    weights = train(x[mask], y[mask])
    models = {}
    for model, w in weights.items():
        logits = x[~mask] @ w
        decisions = (logits >= 0).astype(int).tolist()
        models[model] = {
            "weights": w,
            "logits": logits.tolist(),
            "decisions": decisions,
            "score": score(y[~mask].tolist(), decisions),
        }
    return models


def run(package, visual, progress):
    dest = package / "Benchmark"
    dest.mkdir(mode=0o700)
    arrays = []
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        rows = thread._worker(
            work, "cad.holdout_worker", {"suite": "bore-transfer/1"}, "results.json"
        )["rows"]
        for r in rows:
            stem = r["family"] + "-" + r["mutation"]
            step = critic._artifact(work, stem + ".step")
            require(attachment.digest(step) == r["sha256"], "wrong challenge source")
            verdict = fit.verdict(r["gauge"], 0)
            require(
                verdict == ("clear" if r["mutation"] == "nominal" else "interference"),
                "incorrect mutation",
            )
            rgb = np.frombuffer(
                critic._artifact(work, stem + ".rgb"), np.uint8
            ).reshape(192, 192, 3)
            arrays.append(rgb)
            png = slices.png(rgb)
            r.update(
                image_sha256=attachment.digest(png),
                defect=verdict == "interference",
                split="train" if r["family"] in TRAIN else "test",
            )
            (dest / (stem + ".png")).write_bytes(png)
            (dest / (stem + ".step")).write_bytes(step)
            write(
                dest / (stem + ".step.json"),
                {
                    **r,
                    "units": "mm",
                    "release": "HOLD",
                    "manufacturing_qualified": False,
                    "scope": "benchmark only; not a product",
                },
            )
    models = evaluate(rows, arrays)
    report = {
        "schema": "hexera/bore-transfer/1",
        "train": list(TRAIN),
        "test": list(TEST),
        "rows": rows,
        "models": models,
        "location_witnesses": localization(rows, arrays),
        "training": "Ridge followed by logistic head optimization. No change to Ministral weights.",
        "scope": "Synthetic through-bore gauge, not qualification. Label 1 means obstruction.",
        "release": "HOLD",
    }
    if visual["status"] == "reviewed":
        files = av.lv.weights(av.snapshot())
        batches = []
        # Sort by input digest, not by mutation label. Only pixels and design intent cross the boundary.
        test = sorted(
            [r for r in rows if r["family"] in TEST], key=lambda r: r["sha256"]
        )
        decisions = []
        for start in range(0, len(test), 2):
            progress(f"held-out model benchmark {start // 2 + 1}/12")
            group = test[start : start + 2]
            prompts = [
                PROMPT
                + f" Required width {2 * (r['required_radius_mm'] - 0.1):.1f} mm, view spans 30 mm."
                for r in group
            ]
            images = np.stack(
                [
                    av.pixels(
                        (
                            dest / (r["family"] + "-" + r["mutation"] + ".png")
                        ).read_bytes()
                    )
                    for r in group
                ]
            )
            result = av.lv.infer(files, images, prompts, "ABC")
            decisions.extend(
                {"A": 0, "B": 1, "C": None}[p["choice"]] for p in result["predictions"]
            )
            batches.append(
                {
                    **result,
                    "prompts": prompts,
                    "images": [r["image_sha256"] for r in group],
                }
            )
            write(dest / f"pass-{start // 2:02}.json", batches[-1])
        models["ministral"] = {
            "batches": batches,
            "decisions": decisions,
            "test_order": [r["sha256"] for r in test],
            "score": score([int(r["defect"]) for r in test], decisions),
        }
    write(dest / "benchmark.json", report)
    return report


def verify(package, reviewed):
    import zlib

    from .strength_study import read

    dest = package / "Benchmark"
    result = read(dest, "benchmark.json")
    rows = result["rows"]
    require(
        result["train"] == list(TRAIN) and result["test"] == list(TEST),
        "unexpected split",
    )
    images = []
    for r in rows:
        stem = r["family"] + "-" + r["mutation"]
        raw = critic._artifact(dest, stem + ".png")
        require(attachment.digest(raw) == r["image_sha256"], "changed benchmark raster")
        require(
            attachment.digest(critic._artifact(dest, stem + ".step")) == r["sha256"]
            and r["defect"] == (r["mutation"] != "nominal")
            and fit.verdict(r["gauge"], 0)
            == ("interference" if r["defect"] else "clear"),
            "changed benchmark fixture",
        )
        rgb = (
            np.frombuffer(zlib.decompress(raw[41:-16]), np.uint8)
            .reshape(192, -1)[:, 1:]
            .reshape(192, 192, 3)
        )
        images.append(rgb)
    models = evaluate(rows, images)
    require(
        result["location_witnesses"] == localization(rows, images),
        "changed localization",
    )
    for name, row in models.items():
        require(row == result["models"][name], "changed benchmark model")
    require(("ministral" in result["models"]) == reviewed, "missing blind benchmark")
    if reviewed:
        model = result["models"]["ministral"]
        test = sorted(
            [r for r in rows if r["family"] in TEST], key=lambda r: r["sha256"]
        )
        require(
            model["test_order"] == [r["sha256"] for r in test]
            and len(model["batches"]) == 12,
            "invalid test order",
        )
        decisions = []
        for i, batch in enumerate(model["batches"]):
            group = test[i * 2 : i * 2 + 2]
            require(
                batch["images"] == [r["image_sha256"] for r in group]
                and batch == read(dest, f"pass-{i:02}.json")
                and batch["prompts"]
                == [
                    PROMPT
                    + f" Required width {2 * (r['required_radius_mm'] - 0.1):.1f} mm, view spans 30 mm."
                    for r in group
                ],
                "swapped benchmark row",
            )
            pixels = np.stack(
                [av.pixels(slices.png(images[rows.index(r)])) for r in group]
            )
            av.lv.validate_batch(batch, pixels, batch["prompts"], "ABC")
            decisions.extend(
                {"A": 0, "B": 1, "C": None}[p["choice"]] for p in batch["predictions"]
            )
        require(
            model["decisions"] == decisions
            and model["score"] == score([int(r["defect"]) for r in test], decisions),
            "altered holdout score",
        )
    return result
