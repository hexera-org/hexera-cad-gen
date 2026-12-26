"""Paired perception, not engineering decisions. Preserve the legacy trial unmodified."""

import numpy as np

from data_gen.cad import attachment, critic, slices

from . import assembly_vision as av
from . import local_vision as lv
from .vehicle_checks import require

TASKS = {
    "shaft": (
        "Look at the very middle of this image. What crosses the center horizontally?",
        "an orange bar",
        "an empty white stripe",
        (140, 140, 160),
    ),
    "keeper": (
        "Look only at the yellow line. What shape is it?",
        "a U with two ends turning upwards",
        "a straight horizontal line",
        (140, 139, 210),
    ),
    "lug": (
        "At the center below the blue block, what separates blue from green?",
        "a horizontal white stripe",
        "nothing, the colors touch",
        (140, 190, 90),
    ),
}

# Frozen external Mistral3ForConditionalGeneration, Transformers 5.24.1,
# torch 2.15.0 CPU, FP32 eager, pinned BF16 weights, logits_to_keep=1.
# The digest covers the shape, exact text, ABC options and RGB model tensor.
ORACLE_INPUT = "ea7557e276606fe9409b750946f6520db197e773163bf093b97c78d362780bae"
ORACLE_LOGITS = (18.962238311767578, 15.020650863647461, 16.141063690185547)


def calibration(batch):
    if batch["input_sha256"] != ORACLE_INPUT:
        return {"status": "unverified: different calibration input"}
    pred = batch["predictions"][0]
    error = max(abs(a - b) for a, b in zip(pred["logits"], ORACLE_LOGITS, strict=True))
    require(
        pred["tokens"] == 163
        and pred["image_tokens"] == 100
        and pred["choice"] == "A"
        and error < 0.005,
        "external reference mismatch",
    )
    return {
        "status": "matched",
        "runtime": "Transformers 5.24.1, torch 2.15.0 CPU FP32 eager",
        "tokens": 163,
        "option_token_ids": [1349, 1398, 1359],
        "reference_logits": list(ORACLE_LOGITS),
        "max_abs_logit_error": error,
        "limit": 0.005,
    }


def crop(image, box):
    x, y, w = box
    require(
        image.shape == (280, 280, 3)
        and 28 <= w <= 280
        and min(x, y) >= w // 2
        and max(x, y) + w - w // 2 <= 280,
        "invalid perception crop",
    )
    ids = ((np.arange(280) + 0.5) * w / 280).astype(int) - w // 2
    return image[y + ids[:, None], x + ids]


def prompt(which, reverse):
    q, a, b, _ = TASKS[which]
    if reverse:
        a, b = b, a
    return f"{q} A: {a}. B: {b}. C: unclear."


def paired(files, images, questions, expected):
    batches = []
    for reverse, question in enumerate(questions):
        row = lv.infer(files, np.stack(images), [question] * len(images), "ABC")
        letters = "".join(p["choice"] for p in row["predictions"])
        decoded = letters.translate(str.maketrans("AB", "BA")) if reverse else letters
        batches.append({**row, "prompt": question, "decoded": decoded})
    correct = [
        a == b == label
        for a, b, label in zip(
            batches[0]["decoded"], batches[1]["decoded"], expected, strict=True
        )
    ]
    return {
        "batches": batches,
        "expected": expected,
        "correct_in_both_orders": correct,
        "passed_pairs": sum(all(correct[j : j + 2]) for j in range(0, len(correct), 2)),
    }


def parity(files, image, question):
    args = files, image[None, ...], [question], "ABC"
    live = lv.infer(*args)
    ref = lv.infer(*args, reference=True)
    a, b = live["predictions"][0], ref["predictions"][0]
    error = max(abs(x - y) for x, y in zip(a["logits"], b["logits"], strict=True))
    require(
        live["input_sha256"] == ref["input_sha256"]
        and a["tokens"] == b["tokens"]
        and a["choice"] == b["choice"]
        and error < 0.05,
        "reference scoring mismatch",
    )
    return {
        "primary": live,
        "external": calibration(live),
        "reference": ref,
        "max_abs_logit_error": error,
        "limit": 0.05,
        "prompt": question,
        "reference_sha256": attachment.digest(
            lv.WORKER.with_name("vision_reference.py").read_bytes()
        ),
        "scope": "Independent single-example NumPy implementation; not vendor chat parity",
    }


def run(files, contexts, audit, progress):
    trials = {}
    for which, (_, _, _, box) in TASKS.items():
        if progress:
            progress("perception / " + which)
        images = []
        samples = []
        for folder, *_ in contexts:
            for prefix in ("", "control-"):
                name = prefix + which + ".png"
                raw = critic._artifact(folder, name)
                require(
                    attachment.digest(raw)
                    == audit["trials"][which]["batch"]["images"][len(images)],
                    "wrong control image",
                )
                im = crop(av.pixels(raw), box)
                image = slices.png(im)
                stem = "focus-" + name
                (folder / stem).write_bytes(image)
                samples.append(
                    {
                        "image": folder.name + "/" + stem,
                        "source": folder.name + "/" + name,
                        "sha256": attachment.digest(image),
                        "source_sha256": attachment.digest(raw),
                    }
                )
                images.append(im)
        trials[which] = {
            "samples": samples,
            "roi": list(box),
            **paired(files, images, [prompt(which, b) for b in (False, True)], "ABAB"),
        }
        if which == "keeper":
            audit["reference_check"] = parity(files, images[0], prompt(which, False))
    audit["perception"] = {
        "trials": trials,
        "passed_pairs": sum(t["passed_pairs"] for t in trials.values()),
        "distinct_pairs": len(
            {
                tuple(s["sha256"] for s in t["samples"][j : j + 2])
                for t in trials.values()
                for j in (0, 2)
            }
        ),
        "authority": "observations only; familiar controls",
    }


def verify(package, audit):
    score = 0
    require(
        set(audit["perception"]["trials"]) == set(TASKS), "missing perception trial"
    )
    for which, trial in audit["perception"]["trials"].items():
        images = []
        for i, item in enumerate(trial["samples"]):
            raw = critic._artifact(package, item["source"])
            im = crop(av.pixels(raw), TASKS[which][-1])
            require(
                attachment.digest(raw)
                == item["source_sha256"]
                == audit["trials"][which]["batch"]["images"][i]
                and slices.png(im) == critic._artifact(package, item["image"])
                and attachment.digest(slices.png(im)) == item["sha256"],
                "changed focus",
            )
            images.append(im)
        if which == "keeper":
            check = audit["reference_check"]
            require(
                check["external"] == calibration(check["primary"]),
                "changed external reference",
            )
            primary, reference = [
                check[k]["predictions"][0] for k in ("primary", "reference")
            ]
            error = max(
                abs(a - b)
                for a, b in zip(primary["logits"], reference["logits"], strict=True)
            )
            require(
                error == check["max_abs_logit_error"]
                and error < 0.05
                and primary["choice"] == reference["choice"]
                and primary["tokens"] == reference["tokens"],
                "reference evidence changed",
            )
            for name in ("primary", "reference"):
                lv.validate_batch(
                    audit["reference_check"][name],
                    images[0][None, ...],
                    [prompt(which, False)],
                    "ABC",
                )
        good = [True] * 4
        for swap, batch in zip((False, True), trial["batches"], strict=True):
            q = prompt(which, swap)
            lv.validate_batch(batch, np.stack(images), [q] * 4, "ABC")
            letters = "".join(p["choice"] for p in batch["predictions"])
            decoded = letters.translate(str.maketrans("AB", "BA")) if swap else letters
            require(
                batch["prompt"] == q and decoded == batch["decoded"],
                "altered perception decision",
            )
            good = [
                prior and answer == truth
                for prior, answer, truth in zip(good, decoded, "ABAB", strict=True)
            ]
        pairs = int(all(good[:2])) + int(all(good[2:]))
        require(
            trial["passed_pairs"] == pairs and trial["correct_in_both_orders"] == good,
            "wrong perception score",
        )
        score += pairs
    require(score == audit["perception"]["passed_pairs"], "wrong perception total")
    return score
