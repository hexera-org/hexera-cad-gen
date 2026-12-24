"""Build fresh from the private metered campaign; never call inference."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen.cad import attachment, critic, edits, product, recipes
from data_gen.strict import key

from . import vehicle_checks as checks
from . import vehicle_pilot as pilot


def drawings(root):
    original = pilot.answers(root)
    panel, master = pilot.wing_drawings(root)
    rotor = pilot.revised(root)
    return {
        "wing": (original["panel"], {}),
        "disc-original": (original["rotor"], {}),
        "frame": (panel, {}),
        "frame-alt": (panel, {"ribs": 7, "span": 695.0}),
        "disc": (rotor, {}),
        "disc-alt": (rotor, {"vanes": 36}),
        "master": (master, {}),
        "master-alt": (master, {"span": 1100, "tip_chord": 245, "tip_twist": -2}),
    }


def rejection(fn, reason, *args):
    try:
        fn(*args)
    except ValueError as exc:
        if str(exc) != reason:
            raise
        return reason
    raise ValueError("expected rejected original")


def inspect(folder):
    result = {
        "initial": {
            "wing": rejection(checks.panel, "short rib web", folder / "wing", 9, 812.8),
            "rotor": rejection(
                checks.rotor, "pad track encroachment", folder / "disc-original", 30
            ),
        }
    }
    for suffix, count, span, n, tip, twist in [
        ("", 9, 812.8, 30, 214, -3),
        ("-alt", 7, 695, 36, 245, -2),
    ]:
        result["frame" + suffix] = checks.panel(
            folder / ("frame" + suffix), count, span
        )
        result["master" + suffix] = checks.master(
            folder / ("master" + suffix), 1100 if suffix else 900, tip, twist
        )
        result["disc" + suffix] = checks.rotor(folder / ("disc" + suffix), n)
    result["bell_delta"] = edits.compare(
        *[
            critic._artifact(folder, f"{tag}/ventilated_rotor/model.step")
            for tag in ("disc-original", "disc")
        ],
        {"mode": "remove", "windows": [["ring_z", 0, 0, 23, 19, 68, 106]]},
    )
    checks.require(
        result["bell_delta"]["status"] == "pass"
        and result["bell_delta"]["removed"]["volume_mm3"] > 0,
        "unverified repair locality",
    )
    return result


def run(root, folder, *, replay):
    batch = drawings(root)
    if replay:
        recipes.private(folder)
    else:
        folder.mkdir(mode=0o700)

    def build(name):
        recipe, changes = batch[name]
        return product.run(folder / name, recipe, overrides=changes, replay=replay)[
            "product_id"
        ]

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = dict(zip(batch, pool.map(build, batch), strict=True))
    result = {
        "products": ids,
        "checks": inspect(folder),
        "manufacturing_qualified": False,
    }
    raw = attachment.encode(result)
    if replay:
        checks.require(
            critic._artifact(folder, "review.json") == raw, "changed campaign evidence"
        )
    else:
        (folder / "review.json").write_bytes(raw)
    return {
        "review_id": key(result),
        "replay": replay,
        "products": len(batch),
        "manufacturing_qualified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.root, args.folder, replay=args.replay)))
