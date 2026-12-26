"""Development probe: classify every passage independently, never select with a gauge."""

import numpy as np

from data_gen.cad import attachment, critic, slices
from data_gen.strict import key

from . import local_vision as lv
from . import port_witness
from .production_metadata import write
from .strength_study import read
from .vehicle_checks import require

QUESTION = "Look at the white vertical stripe down the center. Does a horizontal blue bar cross this stripe anywhere? "
PROMPTS = [
    QUESTION + "A: yes. B: no. C: unclear.",
    QUESTION + "A: no. B: yes. C: unclear.",
]


def windows(image):
    # The top rim is always visible in this fixture family. Find each mouth
    # without looking at the interior, the other planes, or a part recipe.
    blue = image[:, :, 0] < 145
    top = np.flatnonzero(blue.any(axis=1))
    require(len(top) > 3, "missing port rim")
    walls = port_witness.spans(blue[top[0] + 2])
    require(len(walls) == 4, "ambiguous port rim")
    for j in range(3):
        x = (walls[j][1] + walls[j + 1][0]) // 2
        require(35 <= x <= 245, "cropped port")
        # Horizontal magnification only. No color overlay or defect mask.
        yield x, np.repeat(image[:, x - 35 : x + 35], 4, axis=1)


def collect(images):
    links = {}
    crops = {}
    for digest, image in images.items():
        links[digest] = []
        for x, rgb in windows(image):
            h = attachment.digest(rgb.tobytes())
            links[digest].append({"center_px": x, "tensor_sha256": h})
            crops[h] = rgb
    require(1 <= len(crops) <= 12, "port detail budget exceeded")
    return links, crops


def classify(files, images, progress, folder):
    _, crops = collect(images)
    for i, h in enumerate(sorted(crops)):
        if progress:
            progress(f"individual port inspection {i + 1}/{len(crops)}")
        rgb = crops[h]
        (folder / f"detail-{i:02}.png").write_bytes(slices.png(rgb))
        result = lv.infer(files, np.stack([rgb, rgb]), PROMPTS, "ABC")
        write(
            folder / f"detail-{i:02}.json",
            {"prompts": PROMPTS, "tensor_sha256": h, **result},
        )


def decision(answers):
    require(
        len(answers) == 3 and set(answers) <= {"yes", "no", "unclear"},
        "invalid port answers",
    )
    if "unclear" in answers or answers.count("yes") > 1:
        return "unclear"
    if "yes" not in answers:
        return "clear"
    return ("left", "middle", "right")[answers.index("yes")]


def evaluate(folder, images):
    links, crops = collect(images)
    votes = {}
    for i, h in enumerate(sorted(crops)):
        stem = f"detail-{i:02}"
        row = read(folder, stem + ".json")
        require(
            row["tensor_sha256"] == h
            and row["prompts"] == PROMPTS
            and critic._artifact(folder, stem + ".png") == slices.png(crops[h]),
            "changed port detail",
        )
        lv.validate_batch(row, np.stack([crops[h]] * 2), PROMPTS, "ABC")
        choices = "".join(p["choice"] for p in row["predictions"])
        votes[h] = {
            "image": stem + ".png",
            "batch": stem + ".json",
            "batch_id": key(row),
            "answer": {"AB": "yes", "BA": "no"}.get(choices, "unclear"),
        }
    return {
        "scope": "Same coupons, development probe only. All gaps magnified 4x horizontally. Repeated tensors scored once.",
        "unique_tensors": len(votes),
        "votes": votes,
        "windows": links,
        "decisions": {
            digest: decision([votes[w["tensor_sha256"]]["answer"] for w in seq])
            for digest, seq in links.items()
        },
    }
