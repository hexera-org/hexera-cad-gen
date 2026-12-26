"""Independent single-example FP32 reference for the pinned short-sequence scorer.

See Transformers v5.0.0 modeling_{pixtral,mistral3,ministral3}. This is a
numerical cross-check, not an assertion of vendor or chat decoding parity.
"""

import json
import math
import re
import sys
from itertools import pairwise
from pathlib import Path

import numpy as np


def tokens(model, text):
    ranks = {tuple(pair): i for i, pair in enumerate(model["merges"])}
    output = []
    chunks = re.findall(
        r"[^\r\na-zA-Z0-9]?[A-Z]*[a-z]+|[^\r\na-zA-Z0-9]?[A-Z]+[a-z]*|[0-9]| ?[^\sa-zA-Z0-9]+[\r\n/]*|\s*[\r\n]+|\s+(?!\S)|\s+",
        text,
    )
    if "".join(chunks) != text or not text.isascii():
        raise ValueError("unsupported reference text")
    for chunk in chunks:
        chunk = chunk.replace(" ", "Ġ").replace("\n", "Ċ")
        pieces = list(chunk)
        if model["vocab"].get(chunk, 0) >= 1000:
            pieces = [chunk]
        while len(pieces) > 1:
            candidates = [
                (ranks[p], j) for j, p in enumerate(pairwise(pieces)) if p in ranks
            ]
            if not candidates:
                break
            _, j = min(candidates)
            pieces[j : j + 2] = ["".join(pieces[j : j + 2])]
        output.extend(model["vocab"][item] for item in pieces)
    return output


def rotary(values, grid):
    length, _, dim = values.shape
    index = np.arange(dim // 2, dtype=np.float64)
    if grid:
        y, x = np.unravel_index(np.arange(length), grid)
        scale = 10000 ** (-2 * index / dim)
        phase = np.hstack([np.outer(y, scale[::2]), np.outer(x, scale[1::2])])
    else:
        bounds = [
            dim * math.log(16384 / (math.tau * v)) / (2 * math.log(1000000))
            for v in (32, 1)
        ]
        ratio = np.interp(
            index, [math.floor(bounds[0]), math.ceil(bounds[1])], [1, 1 / 16]
        )
        phase = np.outer(np.arange(length), ratio * 1e6 ** (-2 * index / dim))
    z = values[:, :, : dim // 2] + 1j * values[:, :, dim // 2 :]
    turned = z * np.exp(1j * phase[:, None, :])
    return np.concatenate([turned.real, turned.imag], axis=-1).astype(np.float32)


def attention(q, k, v, causal):
    # Explicit head expansion, no grouped reshape or fused attention.
    repeat = q.shape[1] // k.shape[1]
    keys = np.repeat(k, repeat, axis=1)
    values = np.repeat(v, repeat, axis=1)
    scores = np.einsum("ihd,jhd->hij", q, keys) / math.sqrt(q.shape[-1])
    if causal:
        scores[
            :, np.triu_indices(len(q), 1)[0], np.triu_indices(len(q), 1)[1]
        ] = -np.inf
    weights = np.exp(scores - scores.max(axis=-1, keepdims=True))
    weights /= weights.sum(axis=-1, keepdims=True)
    return np.einsum("hij,jhd->ihd", weights, values).reshape(len(q), -1)


def run(root, image, question, options):
    index = {}
    for file in root.glob("*.safetensors"):
        with file.open("rb") as stream:
            size = int.from_bytes(stream.read(8), "little")
            for name, meta in json.loads(stream.read(size)).items():
                if name.endswith(".weight"):
                    index[name[:-7]] = (
                        file,
                        size + 8 + meta["data_offsets"][0],
                        meta["shape"],
                    )

    def weight(name, rows=None):
        file, start, shape = index[name]
        raw = np.memmap(file, mode="r", dtype="<u2", offset=start, shape=tuple(shape))
        bits = np.zeros((raw if rows is None else raw[rows]).shape, dtype="<f4")
        bits.view("<u2").reshape(-1, 2)[:, 1] = (
            raw if rows is None else raw[rows]
        ).ravel()
        return bits

    def norm(x, name):
        return (
            x
            * (np.mean(np.square(x), axis=1, keepdims=True) + 1e-5) ** -0.5
            * weight(name)
        )

    def layers(x, grid=None):
        for i in range(24 if grid else 34):
            base = (
                f"vision_tower.transformer.layers.{i}."
                if grid
                else f"language_model.model.layers.{i}."
            )
            pre = norm(x, base + ("attention_norm" if grid else "input_layernorm"))
            att = base + ("attention." if grid else "self_attn.")
            q, k, v = [
                (pre @ weight(att + letter + "_proj").T).reshape(
                    len(x), -1, 64 if grid else 128
                )
                for letter in "qkv"
            ]
            x = (
                x
                + attention(rotary(q, grid), rotary(k, grid), v, not grid)
                @ weight(att + "o_proj").T
            )
            pre = norm(x, base + ("ffn_norm" if grid else "post_attention_layernorm"))
            mlp = base + ("feed_forward." if grid else "mlp.")
            u = pre @ weight(mlp + "gate_proj").T
            hidden = (u / (1 + np.exp(-np.clip(u, -80, 80)))) * (
                pre @ weight(mlp + "up_proj").T
            )
            x = x + hidden @ weight(mlp + "down_proj").T
        return x

    h, w, _ = image.shape
    grid = h // 14, w // 14
    rgb = (
        (image / 255 - [0.48145466, 0.4578275, 0.40821073])
        / [0.26862954, 0.26130258, 0.27577711]
    ).astype(np.float32)
    windows = np.lib.stride_tricks.sliding_window_view(rgb, (14, 14), axis=(0, 1))[
        ::14, ::14
    ]
    x = np.einsum(
        "ijcxy,dcxy->ijd", windows, weight("vision_tower.patch_conv"), optimize=True
    ).reshape(-1, 1024)
    x = layers(norm(x, "vision_tower.ln_pre"), grid)
    prefix = "multi_modal_projector."
    x = norm(x, prefix + "norm").reshape(*grid, 1024)
    x = np.stack(
        [
            x[i : i + 2, j : j + 2].transpose(2, 0, 1).ravel()
            for i in range(0, grid[0], 2)
            for j in range(0, grid[1], 2)
        ]
    )
    x = (
        x
        @ weight(prefix + "patch_merger.merging_layer").T
        @ weight(prefix + "linear_1").T
    )
    x = x * 0.5 * (1 + np.vectorize(math.erf)(x / math.sqrt(2))).astype(np.float32)
    image_embedding = x @ weight(prefix + "linear_2").T
    model = json.loads((root / "tokenizer.json").read_bytes())["model"]
    image_ids = ([10] * (w // 28) + [12]) * (h // 28)
    image_ids[-1] = 13
    ids = [
        1,
        17,
        *tokens(
            model, "Answer the multiple choice question with just the correct letter."
        ),
        18,
        3,
        *image_ids,
        *tokens(model, question),
        4,
        34,
        35,
        *tokens(model, "Answer:"),
    ]
    x = weight("language_model.model.embed_tokens", ids)
    x[np.array(ids) == 10] = image_embedding
    z = norm(layers(x)[-1:], "language_model.model.norm")
    logits = (
        weight("language_model.lm_head", [model["vocab"]["Ġ" + k] for k in options])
        @ z.T
    ).ravel()
    return {
        "tokens": len(ids),
        "image_tokens": len(image_embedding),
        "choice": options[int(np.argmax(logits))],
        "logits": logits.tolist(),
    }


if __name__ == "__main__":
    job = json.loads(sys.stdin.buffer.readline())
    data = np.frombuffer(sys.stdin.buffer.read(), dtype=np.uint8).reshape(job["shape"])
    if len(data) != 1 or data.size > 280 * 280 * 3:
        raise ValueError("reference budget")
    print(
        json.dumps(
            [run(Path("/weights"), data[0], job["questions"][0], job["options"])],
            allow_nan=False,
        )
    )
