"""Offline CPU forward pass for a single pinned Ministral 3 8B Reasoning checkpoint.

One image and a short ASCII question per example. Score the next token only;
no sampling, remote code, training, or arbitrary checkpoint architectures.
"""

import json
import math
import re
import sys
from itertools import pairwise
from pathlib import Path

import numpy as np


class Weights:
    """Stream BF16 tensors individually instead of materializing the 17.8 GB model."""

    def __init__(self, root):
        self.index = {}
        for path in sorted(root.glob("*.safetensors")):
            with path.open("rb") as stream:
                size = int.from_bytes(stream.read(8), "little")
                header = json.loads(stream.read(size))
            for name, info in header.items():
                if name == "__metadata__":
                    continue
                start, end = info["data_offsets"]
                shape = tuple(info["shape"])
                if info["dtype"] != "BF16" or end - start != math.prod(shape) * 2:
                    raise ValueError("unexpected tensor")
                self.index[name] = path, 8 + size + start, shape

    def __call__(self, name, rows=None):
        path, offset, shape = self.index[name + ".weight"]
        raw = np.memmap(path, mode="r", dtype="<u2", offset=offset, shape=shape)
        if rows is not None:
            raw = raw[rows]
        data = raw.astype("<u4")
        data <<= 16
        return data.view("<f4")


class Tokenizer:
    # ASCII restriction of the checkpoint's byte-level pre-tokenizer.
    split = re.compile(
        r"[^\r\na-zA-Z0-9]?[A-Z]*[a-z]+|[^\r\na-zA-Z0-9]?[A-Z]+[a-z]*|[0-9]| ?[^\sa-zA-Z0-9]+[\r\n/]*|\s*[\r\n]+|\s+(?!\S)|\s+"
    )

    def __init__(self, path):
        model = json.loads(path.read_bytes())["model"]
        self.vocab = model["vocab"]
        self.ranks = {tuple(pair): i for i, pair in enumerate(model["merges"])}

    def encode(self, text):
        if not re.fullmatch(r"[ -~\n]{1,2048}", text):
            raise ValueError("expected short ASCII text")
        result = []
        for chunk in self.split.findall(text):
            chunk = chunk.replace(" ", "Ġ").replace("\n", "Ċ")
            if chunk in self.vocab and self.vocab[chunk] >= 1000:
                result.append(self.vocab[chunk])
                continue
            pieces = list(chunk)
            while len(pieces) > 1:
                rank, i = min(
                    (self.ranks.get(pair, math.inf), i)
                    for i, pair in enumerate(pairwise(pieces))
                )
                if rank == math.inf:
                    break
                pieces[i : i + 2] = [pieces[i] + pieces[i + 1]]
            result.extend(self.vocab[p] for p in pieces)
        return result


def norm(x, scale):
    return x / np.sqrt(np.mean(x * x, axis=-1, keepdims=True) + 1e-5) * scale


def angles(length, grid):
    if grid:
        y, x = np.indices(grid, dtype=np.float32).reshape(2, -1, 1)
        freq = 10000.0 ** (-np.arange(32, dtype=np.float32) / 32)
        phase = np.concatenate((y * freq[::2], x * freq[1::2]), axis=-1)
    else:
        # YaRN: keep high frequencies, interpolate low ones by factor 16.
        i = np.arange(64, dtype=np.float32)
        lo, hi = [
            64 * math.log(16384 / (2 * math.pi * n)) / math.log(1e6) for n in (32, 1)
        ]
        ramp = np.clip((i - math.floor(lo)) / (math.ceil(hi) - math.floor(lo)), 0, 1)
        freq = 1e6 ** (-i / 64) * (1 - ramp * 15 / 16)
        phase = np.arange(length, dtype=np.float32)[:, None] * freq
    return np.cos(phase), np.sin(phase)


def rotate(x, cos, sin):
    a, b = np.split(x, 2, axis=-1)
    return np.concatenate((a * cos - b * sin, b * cos + a * sin), axis=-1)


def block(x, w, prefix, rope, mask):
    # Shapes: independent examples, sequence positions, hidden units.
    batch, length, hidden = x.shape
    vision = mask is None
    dim = 64 if vision else 128
    attn = prefix + ("attention." if vision else "self_attn.")
    mlp = prefix + ("feed_forward." if vision else "mlp.")
    z = norm(x, w(prefix + ("attention_norm" if vision else "input_layernorm")))

    def project(name):
        y = z.reshape(-1, hidden) @ w(attn + name + "_proj").T
        return y.reshape(batch, length, -1, dim).transpose(0, 2, 1, 3)

    q = rotate(project("q"), *rope)
    k = rotate(project("k"), *rope)
    v = project("v")
    # Group query heads by shared key/value head. Process one example at a time.
    out = np.empty_like(x)
    for i in range(batch):
        keys = k.shape[1]
        scores = q[i].reshape(keys, -1, dim) @ k[i].swapaxes(-1, -2)
        scores = scores.reshape(-1, length, length)
        scores *= dim**-0.5
        if not vision:
            scores += mask
        scores -= scores.max(-1, keepdims=True)
        np.exp(scores, out=scores)
        scores /= scores.sum(-1, keepdims=True)
        y = scores.reshape(keys, -1, length) @ v[i]
        out[i] = y.reshape(-1, length, dim).transpose(1, 0, 2).reshape(length, hidden)
    x += (out.reshape(-1, hidden) @ w(attn + "o_proj").T).reshape(x.shape)
    z = norm(
        x, w(prefix + ("ffn_norm" if vision else "post_attention_layernorm"))
    ).reshape(-1, hidden)
    gate = z @ w(mlp + "gate_proj").T
    gate /= 1 + np.exp(np.clip(-gate, -80, 80))
    gate *= z @ w(mlp + "up_proj").T
    x += (gate @ w(mlp + "down_proj").T).reshape(x.shape)
    return x


def vision(images, w):
    n, height, width, _ = images.shape
    h, b = height // 14, width // 14
    pixels = images.astype(np.float32) / 255
    pixels -= [0.48145466, 0.4578275, 0.40821073]
    pixels /= [0.26862954, 0.26130258, 0.27577711]
    patches = (
        pixels.reshape(n, h, 14, b, 14, 3).transpose(0, 1, 3, 5, 2, 4).reshape(-1, 588)
    )
    x = patches @ w("vision_tower.patch_conv").reshape(1024, 588).T
    x = norm(x, w("vision_tower.ln_pre")).reshape(n, h * b, 1024)
    rope = angles(h * b, (h, b))
    for i in range(24):
        x = block(x, w, f"vision_tower.transformer.layers.{i}.", rope, None)
    p = "multi_modal_projector."
    x = norm(x, w(p + "norm")).reshape(n, h // 2, 2, b // 2, 2, 1024)
    # Unfold each 2x2 neighborhood in channel-major order.
    x = x.transpose(0, 1, 3, 5, 2, 4).reshape(-1, 4096)
    x = x @ w(p + "patch_merger.merging_layer").T
    x = x @ w(p + "linear_1").T
    # GELU with a bounded polynomial approximation of the normal CDF.
    u = np.abs(x)
    t = 1 / (1 + 0.2316419 * u)
    tail = (
        t
        * np.polynomial.polynomial.polyval(
            t,
            np.array(
                [0.31938153, -0.356563782, 1.781477937, -1.821255978, 1.330274429],
                dtype=np.float32,
            ),
        )
        * np.exp(-u * u / 2)
        / math.sqrt(2 * math.pi)
    )
    x *= np.where(x >= 0, 1 - tail, tail)
    return (x @ w(p + "linear_2").T).reshape(n, -1, 4096)


def predict(root, images, questions, options):
    n, height, width, channels = images.shape
    if (
        images.dtype != np.uint8
        or channels != 3
        or height % 28
        or width % 28
        or not 1 <= n <= 4
        or not 0 < height * width <= 240000
        or n != len(questions)
        or not re.fullmatch(r"AB(?:C(?:D(?:E(?:F)?)?)?)?", options)
    ):
        raise ValueError("invalid classification batch")
    tokenizer = Tokenizer(root / "tokenizer.json")
    system = tokenizer.encode(
        "Answer the multiple choice question with just the correct letter."
    )
    ids = [10] * (width // 28) + [12]
    ids *= height // 28
    ids[-1] = 13
    prefix = [1, 17, *system, 18, 3, *ids]
    sequences = [
        prefix + tokenizer.encode(q) + [4, 34, 35] + tokenizer.encode("Answer:")
        for q in questions
    ]
    length = max(map(len, sequences))
    if n * length > 1024:
        raise ValueError("too many input tokens")
    tokens = np.array([s + [11] * (length - len(s)) for s in sequences])
    w = Weights(root)
    features = vision(images, w)
    x = w("language_model.model.embed_tokens", tokens)
    x[tokens == 10] = features.reshape(-1, 4096)
    mask = np.triu(np.full((length, length), -np.inf, dtype=np.float32), 1)
    rope = angles(length, None)
    for i in range(34):
        x = block(x, w, f"language_model.model.layers.{i}.", rope, mask)
    z = x[np.arange(n), [len(s) - 1 for s in sequences]]
    z = norm(z, w("language_model.model.norm"))
    choices = [tokenizer.vocab["Ġ" + c] for c in options]
    logits = z @ w("language_model.lm_head", choices).T
    if not np.isfinite(logits).all():
        raise ValueError("nonfinite output")
    return [
        {
            "tokens": len(s),
            "image_tokens": features.shape[1],
            "logits": row.tolist(),
            "choice": options[row.argmax()],
        }
        for s, row in zip(sequences, logits, strict=True)
    ]


if __name__ == "__main__":
    job = json.loads(sys.stdin.buffer.readline())
    data = np.frombuffer(sys.stdin.buffer.read(), dtype=np.uint8).reshape(job["shape"])
    result = predict(Path("/weights"), data, job["questions"], job["options"])
    print(json.dumps(result, allow_nan=False))
