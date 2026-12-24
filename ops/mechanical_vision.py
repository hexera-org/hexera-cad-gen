"""Fresh shuffled image review. No network calls or access to the paid broker."""

import argparse
import base64
import json
import math
import secrets
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import astra, critic, edits, session, viewport
from data_gen.cad.slices import png
from data_gen.run import write
from data_gen.strict import key, loads


def fixtures():
    def radial(n, r, w, h, z, d, skip=False):
        for i in range(n - int(skip)):
            angle = 360 * i / n
            yield [
                "rotbox",
                r * math.cos(math.radians(angle)),
                r * math.sin(math.radians(angle)),
                z,
                w,
                h,
                d,
                angle if angle <= 180 else angle - 360,
            ]

    def stock(*shapes):
        return [("add", s) for s in shapes]

    def cut(*shapes):
        return [("cut", s) for s in shapes]

    for variant, code in enumerate(("keep", "missing", "wrong_size")):
        yield (
            "gear",
            "A hub with 12 uniformly spaced rectangular teeth and a central 8 mm diameter through bore. Tooth profile simplified.",
            code,
            stock(["z", 0, 0, 0, 8, 18], *radial(12, 19, 6, 4, 0, 8, variant == 1))
            + cut(["z", 0, 0, -1, 10, 7 if variant == 2 else 4]),
            ["top", "bottom", "upper_front_right"],
        )
        yield (
            "impeller",
            "A disk with seven equally spaced radial blades reaching to the rim, a central raised hub and a shaft opening.",
            code,
            stock(
                ["z", 0, 0, 0, 4, 24],
                ["z", 0, 0, 3, 10, 7],
                *radial(
                    7,
                    12 if variant == 2 else 15,
                    12 if variant == 2 else 18,
                    2,
                    3,
                    9,
                    variant == 1,
                ),
            )
            + cut(["z", 0, 0, -1, 16, 3]),
            ["top", "front", "upper_front_left"],
        )
    for variant, code in enumerate(("keep", "blocked", "misplaced")):
        yield (
            "enclosure",
            "Open-top tray. Exactly one rectangular cable opening centered horizontally through the front wall. Rear wall must be intact.",
            code,
            stock(["box", 0, 0, 0, 48, 32, 20])
            + cut(
                ["box", 3, 3, 3, 42, 26, 19],
                [
                    "box",
                    18,
                    28 if variant == 2 else -1,
                    7,
                    12,
                    2 if variant == 1 else 5,
                    7,
                ],
            ),
            ["front", "back", "upper_front_right"],
        )
        yield (
            "manifold",
            "Block with a horizontal through passage along X. Two equal top ports aligned on the passage centerline must connect to it. Inspect the right port.",
            code,
            stock(["box", 0, 0, 0, 56, 24, 24])
            + cut(
                ["x", -1, 12, 12, 58, 4],
                ["z", 12, 12, 12, 13, 4],
                ["z", 44, 5 if variant == 2 else 12, 18 if variant == 1 else 12, 13, 4],
            ),
            ["top", "right", "section"],
        )
    for variant, code in enumerate(("keep", "missing", "misplaced")):
        yield (
            "support",
            "Bridge with two symmetric legs, central top hole and two triangular gussets facing inward under the deck. The hole is centered between legs.",
            code,
            stock(
                ["box", 0, 0, 24, 50, 16, 6],
                ["box", 0, 0, 0, 6, 16, 25],
                ["box", 44, 0, 0, 6, 16, 25],
                ["profile3d", 0, 10, 0, 4, 0, -1, 0, 1, 0, 0, 3, 5, 10, 19, 25, 5, 25],
                *(
                    [
                        [
                            "profile3d",
                            0,
                            10,
                            0,
                            4,
                            0,
                            -1,
                            0,
                            1,
                            0,
                            0,
                            3,
                            45,
                            10,
                            45,
                            25,
                            31,
                            25,
                        ]
                    ]
                    if variant != 1
                    else []
                ),
            )
            + cut(["z", 34 if variant == 2 else 25, 8, 22, 10, 3]),
            ["front", "top", "lower_front_right"],
        )
    for variant, code in enumerate(("keep", "missing", "wrong_size")):
        yield (
            "insert",
            "Hexagonal threaded-insert preparation: central 8 mm pilot through hole, top counterbore diameter 14 mm, depth 4. No actual helix on this blank.",
            code,
            stock(["prism", 0, 0, 0, 14, 18, 6, 0])
            + cut(
                ["z", 0, 0, -1, 20, 6 if variant == 2 else 4],
                *([["z", 0, 0, 14, 6, 7]] if variant != 1 else []),
            ),
            ["top", "bottom", "upper_front_right"],
        )


def program(steps):
    return [
        {"id": f"op{i}", "op": op, "shape": shape}
        for i, (op, shape) in enumerate(steps)
    ]


def make(steps, root):
    root.mkdir()
    row = session.measure(
        program(steps), [-100, -100, -100, 100, 100, 100], {}, [], root
    )
    if (
        row.get("status") not in ("pass", "fail")
        or not row.get("facts")
        or row["checks"]["single_solid"]["status"] != "pass"
        or row["ineffective_indices"]
    ):
        raise ValueError("invalid trial")
    return root / "preview/part.step"


def vision(step, brief, views):
    images = []
    tiles = []
    for name in views:
        opts = {"direction": viewport.VIEWS.get(name, viewport.OBLIQUE.get(name))}
        if name == "section":
            opts = {
                "direction": [0, -1, 0],
                "cutaway": True,
                "focus_mm": [28, 12, 12],
                "mode": "faces",
            }
        report, image = viewport.inspect(step, opts)
        side = report["side"]
        raw = np.frombuffer(zlib.decompress(image[41:-16]), dtype=np.uint8).reshape(
            side, -1
        )
        tiles.append(raw[:, 1:].reshape(side, side, 3))
        images.append(report["views"]["custom"])
    sheet = png(np.hstack(tiles))
    view = {
        "panel_order": views,
        "side": side,
        "views": dict(zip(views, images, strict=True)),
        "width_mm": report["width_mm"],
        "png_hex": sheet.hex(),
    }
    request = {
        "instructions": critic.INSTRUCTIONS,
        "brief": brief,
        "parameters": {},
        "spec": {"bounds": report["bounds_mm"], "values": {}},
        "images": [view],
        "can_request_view": False,
    }
    return sheet, request


def generate(root):
    root.mkdir(mode=0o700)
    public = {}
    private = {}
    for name, brief, code, steps, views in fixtures():
        private.setdefault(name, []).append((code, steps))
        public[name] = {"brief": brief, "columns": views}
    for name, cases in private.items():
        secrets.SystemRandom().shuffle(cases)
        rows = []
        for i, (_, steps) in enumerate(cases):
            with TemporaryDirectory() as tmp:
                image, request = vision(
                    make(steps, Path(tmp) / "case"),
                    public[name]["brief"],
                    public[name]["columns"],
                )
                packet = astra.body(request)
                public[name].setdefault("request_ids", []).append(key(packet))
                write(root / f"{name}-{i}.request.json", packet)
                rows.append(
                    np.frombuffer(zlib.decompress(image[41:-16]), dtype=np.uint8)
                    .reshape(321, -1)[:, 1:]
                    .reshape(321, 963, 3)
                )
        sheet = png(np.vstack(rows))
        (root / f"{name}.png").write_bytes(sheet)
        public[name]["image_id"] = key(sheet.hex())
    truth = {"cases": private, "nonce": secrets.token_hex(32)}
    write(root / "private.json", truth)
    write(root / "brief.json", {"public": public, "commitment": key(truth)})
    return public


def public_request(packet):
    text, image = packet["input"][0]["content"]
    request = loads(text["text"])
    request["instructions"] = critic.INSTRUCTIONS
    request["images"][0]["png_hex"] = base64.b64decode(
        image["image_url"].removeprefix("data:image/png;base64,"), validate=True
    ).hex()
    if packet != astra.body(request) or request["can_request_view"]:
        raise ValueError("changed or interactive packet")
    return request


def response_label(packet, reply):
    request = public_request(packet)
    decision = astra.answer(reply, request)
    if decision["verdict"] == "suspected":
        return decision["code"]
    return "keep" if decision["verdict"] == "no_issue_observed" else "uncertain"


def score(root, *, responses=False):
    manifest = loads((root / "brief.json").read_bytes())
    if responses:
        answers = {}
        for name, part in manifest["public"].items():
            if name not in {f[0] for f in fixtures()} or len(part["request_ids"]) != 3:
                raise ValueError("bad response plan")
            answers[name] = []
            for i, expected in enumerate(part["request_ids"]):
                packet = loads((root / f"{name}-{i}.request.json").read_bytes())
                if key(packet) != expected:
                    raise ValueError("changed request")
                reply = loads((root / f"{name}-{i}.response.json").read_bytes())
                answers[name].append(response_label(packet, reply))
    else:
        answers = loads((root / "answers.json").read_bytes())
    return evaluate(
        root,
        manifest,
        answers,
        root / ("response-score.json" if responses else "score.json"),
    )


def evaluate(root, manifest, answers, destination):
    """Only open private truth after the complete set of predictions is frozen."""
    if answers.keys() != manifest["public"].keys() or any(
        not isinstance(row, list)
        or len(row) != 3
        or any(v not in (*critic.CODES, "keep", "uncertain") for v in row)
        for row in answers.values()
    ):
        raise ValueError("invalid predictions")
    truth = loads((root / "private.json").read_bytes())
    if key(truth) != manifest["commitment"]:
        raise ValueError("changed fixtures")
    rows = []
    for name, cases in truth["cases"].items():
        if (
            key((root / f"{name}.png").read_bytes().hex())
            != manifest["public"][name]["image_id"]
        ):
            raise ValueError("changed image")
        with TemporaryDirectory() as tmp:
            reference = make(
                next(steps for code, steps in cases if code == "keep"),
                Path(tmp) / "ref",
            )
            for i, (code, steps) in enumerate(cases):
                current = make(steps, Path(tmp) / str(i))
                delta = edits.compare_files(reference, current, {})
                residual = delta["symmetric_difference_mm3"]
                if delta["status"] != "pass" or (residual == 0) != (code == "keep"):
                    raise ValueError("invalid geometric control")
                rows.append(
                    {
                        "family": name,
                        "row": i,
                        "expected": code,
                        "predicted": answers[name][i],
                        "residual_mm3": residual,
                    }
                )
    summary = {
        "cases": len(rows),
        "correct": sum(r["predicted"] == r["expected"] for r in rows),
        "abstained": sum(r["predicted"] == "uncertain" for r in rows),
        "false_clearances": sum(
            r["predicted"] == "keep" and r["expected"] != "keep" for r in rows
        ),
    }
    write(
        destination,
        {"summary": summary, "rows": rows, "answers_id": key(answers)},
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "score", "score-responses"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            generate(args.directory)
            if args.action == "generate"
            else score(args.directory, responses=args.action == "score-responses")
        )
    )


if __name__ == "__main__":
    main()
