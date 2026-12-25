"""Offline intermediates: resize and build sharp stock before circular finishing."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import lug_finish, recipes
from data_gen.isolation import ROOT
from data_gen.strict import key

from . import face_drive_study, flange_review
from .vehicle_checks import require


def jobs(source):
    result = {
        label: args
        for label, _, _, _, args in face_drive_study.inputs(
            source, relieved=True, tolerant=True, selector=lug_finish.select
        )
    }
    require(len(result) == 32, "incomplete source")
    return result


def stock(source, output, *, replay=False):
    recipes.private(source)
    require(
        not any(
            output.resolve().is_relative_to(root.resolve()) for root in (ROOT, source)
        ),
        "separate output required",
    )
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("new machining study required")
    designs = jobs(source)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        install = flange_review.library(
            work, [args[3][-1] for args in designs.values()]
        )

        def build(label):
            load, dims, edit, hardware, original = designs[label]
            row = flange_review.trial(
                work,
                label,
                load,
                dims,
                edit,
                hardware,
                -2 if label.endswith("short") else 0,
                install,
                original,
                lugs=True,
            )
            require(
                row["status"] == "pass", f"unverified stock {label}: {row['failures']}"
            )
            return row

        with ThreadPoolExecutor(max_workers=5) as pool:
            cases = dict(zip(designs, pool.map(build, designs), strict=True))
        summary = {
            "schema": "face-machining-stock/1",
            "parent": face_drive_study.PARENT,
            "cases": cases,
            "release": "HOLD",
            "manufacturing_qualified": False,
        }
        flange_review.publish(work, output, summary, replay)
    return {"stock_id": key(summary), "replayed": replay}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", action="store_true")
    print(json.dumps(stock(**vars(parser.parse_args()))))
