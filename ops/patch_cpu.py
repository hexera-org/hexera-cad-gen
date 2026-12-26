"""Sandbox entry point for aligned reference/candidate visual patch distances.

Same unmodified BF16 tower as the next-letter reviewer. Stop before token
merging: preserve the 20x20 grid and compare two intermediate levels.
"""

import sys
from pathlib import Path

import numpy as np


def distances(cpu, weights, images):
    if (
        images.dtype != np.uint8
        or images.shape[1:] != (280, 280, 3)
        or not 2 <= len(images) <= 4
    ):
        raise ValueError("invalid tower input")
    pixels = images.astype(np.float32) / 255
    pixels -= [0.48145466, 0.4578275, 0.40821073]
    pixels /= [0.26862954, 0.26130258, 0.27577711]
    patches = (
        pixels.reshape(-1, 20, 14, 20, 14, 3)
        .transpose(0, 1, 3, 5, 2, 4)
        .reshape(-1, 588)
    )
    x = patches @ weights("vision_tower.patch_conv").reshape(1024, 588).T
    x = cpu.norm(x, weights("vision_tower.ln_pre")).reshape(len(images), 400, 1024)
    rope = cpu.angles(400, (20, 20))
    maps = []
    for i in range(16):
        x = cpu.block(x, weights, f"vision_tower.transformer.layers.{i}.", rope, None)
        if i in (7, 15):
            normalized = x / np.linalg.norm(x, axis=-1, keepdims=True)
            # Half the squared chord is cosine distance, without cancellation
            # for nearly identical patches. First image is the reference.
            delta = normalized[1:] - normalized[:1]
            maps.append((0.5 * np.sum(delta**2, axis=-1)).reshape(-1, 20, 20))
    result = np.stack(maps, axis=1)
    if not np.isfinite(result).all():
        raise ValueError("nonfinite patch distance")
    return result.astype("<f4")


if __name__ == "__main__":
    sys.path.insert(0, "/engine")
    import ministral_cpu

    raw = sys.stdin.buffer.read(4 * 280 * 280 * 3 + 1)
    batch = np.frombuffer(raw, np.uint8).reshape(-1, 280, 280, 3)
    values = distances(ministral_cpu, ministral_cpu.Weights(Path("/weights")), batch)
    sys.stdout.buffer.write(values.tobytes())
