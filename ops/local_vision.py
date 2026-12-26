"""Run an offline, isolated multiple-choice vision diagnostic on public CAD packets."""

import argparse
import base64
import json
import subprocess
import sys
import time
import zlib
from hashlib import sha256
from pathlib import Path

import numpy as np

from data_gen.cad import astra, critic, handoff, recipes
from data_gen.isolation import ENV, ROOT, sandbox
from data_gen.run import write
from data_gen.strict import key, loads

MODEL = "mistralai/Ministral-3-8B-Reasoning-2512"
REVISION = "f92c85ca4ef2ea45cb3f5ac7445ff8243a997460"
WORKER = ROOT / "ops/ministral_cpu.py"
SHARDS = [
    "c6ad362f18a10e9e8dc8f1f3951ed0854aeaf427c1531a5b87a2daddf31fb2b2",
    "970b5e0a46bc5f4021082b7e1087f61473d9d13cb2a483d0feb8388e2b64d251",
    "0b7b28ed7e8435c1867c155639fa9212a87d881752d0c4051e7c84726ebd4748",
    "9d3f5740cd785771e26e914b1af5fb7098bceb931b89078563fb8688472c9248",
]
FILES = {
    f"model-{i:05d}-of-00004.safetensors": digest for i, digest in enumerate(SHARDS, 1)
}
FILES["tokenizer.json"] = (
    "577575622324b2e099e2648be26bdeb5e5815ffe66d7004e9e3ddbf421db6bf1"
)


def weights(snapshot):
    result = []
    for name, expected in FILES.items():
        path = (snapshot / name).resolve(strict=True)
        if not path.is_file():
            raise ValueError("expected local weights")
        digest = sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(4 * 1024**2), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ValueError("unexpected checkpoint")
        result.append((path, "/weights/" + name))
    return result


def _input(images, questions, options):
    job = {"shape": list(images.shape), "questions": questions, "options": options}
    return json.dumps(job, allow_nan=False).encode() + b"\n" + images.tobytes()


def infer(files, images, questions, options, *, reference=False):
    worker = WORKER.with_name("vision_reference.py") if reference else WORKER
    raw = _input(images, questions, options)
    start = time.monotonic()
    process = subprocess.run(
        [
            *sandbox(
                None, files=[*files, (worker, "/inference.py")], output_limit=8192
            ),
            "--",
            sys.executable,
            "-I",
            "-B",
            "/inference.py",
        ],
        env=ENV,
        input=raw,
        capture_output=True,
        timeout=300,
        check=False,
    )
    if process.returncode == 137 and len(questions) > 2 and not reference:
        # Bound retry to pairs on hosts where a four-example forward pass
        # exceeds the worker budget. Preserve both invocations for replay.
        children = [
            infer(files, images[j : j + 2], questions[j : j + 2], options)
            for j in range(0, len(questions), 2)
        ]
        batch = {
            "seconds": round(time.monotonic() - start, 3),
            "input_sha256": sha256(raw).hexdigest(),
            "predictions": [p for child in children for p in child["predictions"]],
            "retry_after_exit": 137,
            "sub_batches": children,
        }
        validate_batch(batch, images, questions, options)
        return batch
    if process.returncode:
        raise RuntimeError(f"local inference worker exited {process.returncode}")
    reply = loads(process.stdout)
    batch = {
        "seconds": round(time.monotonic() - start, 3),
        "input_sha256": sha256(raw).hexdigest(),
        "predictions": reply,
    }
    validate_batch(batch, images, questions, options)
    return batch


def validate_batch(batch, images, questions, options):
    reply = batch["predictions"]
    if "sub_batches" in batch:
        children = batch["sub_batches"]
        if not (
            2 < len(questions) <= 4
            and batch.get("retry_after_exit") == 137
            and len(children) == 2
            and reply == [p for child in children for p in child["predictions"]]
        ):
            raise ValueError("invalid retry evidence")
        for start, child in zip((0, 2), children, strict=True):
            validate_batch(
                child, images[start : start + 2], questions[start : start + 2], options
            )
    if batch["input_sha256"] != sha256(_input(images, questions, options)).hexdigest():
        raise ValueError("changed model input")
    if not isinstance(reply, list) or len(reply) != len(questions):
        raise ValueError("missing predictions")
    for row in reply:
        if (
            set(row) != {"tokens", "image_tokens", "logits", "choice"}
            or row["image_tokens"] != images.shape[1] * images.shape[2] // 784
            or type(row["tokens"]) is not int
            or not row["image_tokens"] < row["tokens"] <= 1024 // len(reply)
            or not isinstance(row["logits"], list)
            or len(row["logits"]) != len(options)
            or not all(type(v) is float for v in row["logits"])
            or not np.isfinite(row["logits"]).all()
            or row["choice"] != options[int(np.argmax(row["logits"]))]
        ):
            raise ValueError("invalid logits")


def _colors():
    pixels = np.zeros((2, 112, 112, 3), dtype=np.uint8)
    pixels[0, :, :, 0] = 255
    pixels[1, :, :, 2] = 255
    return pixels, ["What color is this image? A: red. B: blue."] * 2, "AB"


LABELS = ("keep", "missing", "misplaced", "wrong_size", "blocked")
QUESTION = (
    "These three views show the same CAD part. Views from left to right: {views}. "
    "Required design: {brief}\nWhat do you see? "
    "A: correct part. B: missing feature. C: misplaced feature. "
    "D: wrong size. E: blocked opening. Choose one letter."
)


def unpack(packet, public):
    text, image = packet["input"][0]["content"]
    data = loads(text["text"])
    (view,) = data["images"]
    if (
        data["brief"] != public["brief"]
        or view["panel_order"] != public["columns"]
        or view["side"] != 321
        or len(view["panel_order"]) != 3
        or image["type"] != "input_image"
        or not image["image_url"].startswith("data:image/png;base64,")
    ):
        raise ValueError("wrong CAD sheet")
    raw = base64.b64decode(image["image_url"].split(",", 1)[1], validate=True)
    astra._validate_image(raw, view)
    if int.from_bytes(raw[16:20], "big") != 963:
        raise ValueError("expected three horizontal views")
    rgb = (
        np.frombuffer(zlib.decompress(raw[41:-16]), dtype=np.uint8)
        .reshape(321, -1)[:, 1:]
        .reshape(321, 963, 3)
    )

    # Downsample to a multiple of the merged patch size, preserving aspect.
    def resize(x, size):
        coords = (np.arange(size) + 0.5) * len(x) / size - 0.5
        ix = coords.astype(int)
        frac = (coords - ix)[:, None, None]
        return x[ix] * (1 - frac) + x[ix + 1] * frac

    pixels = resize(resize(rgb, 168).swapaxes(0, 1), 504).swapaxes(0, 1)
    return np.rint(pixels).astype(np.uint8)


def prepare(source):
    manifest = loads(critic._artifact(source, "brief.json", 65536))
    if len(manifest["public"]) != 6:
        raise ValueError("expected six mechanical families")
    jobs = []
    for name, public in sorted(manifest["public"].items()):
        if (
            name
            not in {"insert", "enclosure", "manifold", "support", "gear", "impeller"}
            or len(public["request_ids"]) != 3
        ):
            raise ValueError("invalid family")
        images = []
        for i, expected in enumerate(public["request_ids"]):
            packet = loads(
                critic._artifact(source, f"{name}-{i}.request.json", 1048576)
            )
            if key(packet) != expected:
                raise ValueError("changed packet")
            images.append(unpack(packet, public))
        question = QUESTION.format(
            views=", ".join(public["columns"]), brief=public["brief"]
        )
        jobs.append((name, np.stack(images), question))
    return manifest, jobs


def _identity(manifest):
    return {
        "model": MODEL,
        "revision": REVISION,
        "weights": FILES,
        "worker": sha256(WORKER.read_bytes()).hexdigest(),
        "manifest": key(manifest),
        "question": QUESTION,
        "labels": list(LABELS),
    }


def run(snapshot, source, output):
    manifest, jobs = prepare(source)
    output.mkdir(mode=0o700)
    audit = {**_identity(manifest), "batches": {}, "status": "pending"}
    write(output / "inference.json", audit)
    files = weights(snapshot)
    audit["controls"] = infer(files, *_colors())
    write(output / "inference.json", audit)
    if [r["choice"] for r in audit["controls"]["predictions"]] != ["A", "B"]:
        raise ValueError("failed visual controls")
    answers = {}
    for name, images, question in jobs:
        if sha256(WORKER.read_bytes()).hexdigest() != audit["worker"]:
            raise ValueError("worker changed during inference")
        batch = infer(files, images, [question] * 3, "ABCDE")
        audit["batches"][name] = batch
        answers[name] = [
            LABELS[ord(row["choice"]) - 65] for row in batch["predictions"]
        ]
        write(output / "inference.json", audit)
        print(name, batch["seconds"], answers[name], flush=True)
    audit.update(status="predicted", answers_id=key(answers))
    write(output / "answers.json", answers)
    write(output / "inference.json", audit)


BORE_QUESTION = (
    "This is a close-up of a blue metal plate. Is there a white circular hole in the center? "
    "A: Yes, a white circle is visible. B: No, solid blue surface."
)


def crops(request, sites):
    """Sample the same fixed field at every operator-specified top-view location."""
    if not 1 <= len(sites) <= 4:
        raise ValueError("expected one to four sites")
    view = request["images"][0]
    if (
        view["camera"] != {"preset": "full"}
        or view["status"] != "sampled"
        or view["side"] != 321
        or view["views"]["top"]["basis"] != [[1, 0, 0], [0, -1, 0], [0, 0, 1]]
    ):
        raise ValueError("expected sampled full overview")
    raw = bytes.fromhex(view["png_hex"])
    astra._validate_image(raw, view)
    side = view["side"]
    width = int.from_bytes(raw[16:20], "big")
    image = (
        np.frombuffer(zlib.decompress(raw[41:-16]), dtype=np.uint8)
        .reshape(-1, 1 + width * 3)[:, 1:]
        .reshape(-1, width, 3)
    )
    row, col = divmod(view["panel_order"].index("top"), width // side)
    panel = image[row * side : (row + 1) * side, col * side : (col + 1) * side]
    px = []
    tiles = []
    x0, y0, _ = view["focus_mm"]
    scale = side / view["width_mm"]
    for x, y in sites:
        u, v = round(160 + (x - x0) * scale), round(160 + (y0 - y) * scale)
        if not (28 <= u <= side - 28 and 28 <= v <= side - 28) or [u, v] in px:
            raise ValueError("clipped or duplicate crop")
        px.append([u, v])
        tiles.append(panel[v - 28 : v + 28, u - 28 : u + 28].repeat(2, 0).repeat(2, 1))
    return np.stack(tiles), px


def bore_decision(predictions, pixels):
    if (
        len(predictions) != len(pixels)
        or not pixels
        or any(r["choice"] not in ("A", "B") for r in predictions)
    ):
        raise ValueError("inconsistent predictions")
    missing = [
        p for r, p in zip(predictions, pixels, strict=True) if r["choice"] == "B"
    ]
    if len(missing) != 1:
        # The crop question cannot establish conformity of the entire design.
        return {"verdict": "unverified"}
    return {
        "verdict": "suspected",
        "code": "missing",
        "image": 0,
        "panel": "top",
        "pixel": missing[0],
    }


def bores(snapshot, ticket, output, sites):
    """Advisory only. Read one exported reviewer packet, never the session state."""
    packet = loads(critic._artifact(ticket, "request.json"))
    if (
        packet.get("role") != "reviewer"
        or packet.get("ticket") != ticket.name
        or ticket.is_symlink()
    ):
        raise ValueError("expected a reviewer ticket directory")
    entry = {"role": "reviewer", "ticket": ticket.name, "packet_id": key(packet)}
    request = handoff._packet(ticket.parent, entry)
    images, pixels = crops(request, sites)
    if output.resolve().is_relative_to(ticket.resolve()):
        raise ValueError("do not write inside a ticket")
    output.mkdir(mode=0o700)
    batch = infer(weights(snapshot), images, [BORE_QUESTION] * len(sites), "AB")
    decision = critic.validate_reply(
        bore_decision(batch["predictions"], pixels), request
    )
    write(
        output / "inference.json",
        {
            **entry,
            "model": MODEL,
            "revision": REVISION,
            "weights": FILES,
            "worker": sha256(WORKER.read_bytes()).hexdigest(),
            "question": BORE_QUESTION,
            "sites": sites,
            "pixels": pixels,
            "batch": batch,
            "decision_id": key(decision),
        },
    )
    write(output / "decision.json", decision)
    return decision


def score(source, output):
    from . import mechanical_vision

    recipes.private(output)
    manifest, jobs = prepare(source)
    audit = loads(critic._artifact(output, "inference.json"))
    answers = loads(critic._artifact(output, "answers.json"))
    if (
        audit["status"] != "predicted"
        or audit["answers_id"] != key(answers)
        or any(audit[k] != v for k, v in _identity(manifest).items())
        or audit["batches"].keys() != manifest["public"].keys()
    ):
        raise ValueError("mismatched inference audit")
    validate_batch(audit["controls"], *_colors())
    if [r["choice"] for r in audit["controls"]["predictions"]] != ["A", "B"]:
        raise ValueError("failed visual controls")
    for name, images, question in jobs:
        batch = audit["batches"][name]
        validate_batch(batch, images, [question] * 3, "ABCDE")
        if answers[name] != [
            LABELS[ord(r["choice"]) - 65] for r in batch["predictions"]
        ]:
            raise ValueError("changed predictions")
    return mechanical_vision.evaluate(source, manifest, answers, output / "score.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    bore = commands.add_parser(
        "bores", help="inspect a reviewer ticket for one missing bore; advisory only"
    )
    bore.add_argument("snapshot", type=Path)
    bore.add_argument("ticket", type=Path)
    bore.add_argument("output", type=Path)
    bore.add_argument(
        "--site",
        nargs=2,
        metavar=("X", "Y"),
        action="append",
        type=float,
        required=True,
    )
    for action in ("run", "score"):
        cmd = commands.add_parser(action)
        if action == "run":
            cmd.add_argument("snapshot", type=Path)
        cmd.add_argument("source", type=Path)
        cmd.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "run":
        run(args.snapshot, args.source, args.output)
    elif args.action == "bores":
        print(json.dumps(bores(args.snapshot, args.ticket, args.output, args.site)))
    else:
        print(json.dumps(score(args.source, args.output)))
