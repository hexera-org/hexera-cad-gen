"""Build four competing architectures; check all pairs and both input orders."""

import json
import math
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import competition, session

from .explore_bench import workload


def sweep(root):
    public, action = workload()
    task = {
        "schema": "data-gen/task/1",
        "public": public,
        "private": {"regions": action["regions"]},
    }
    programs = iter(action["programs"])

    def propose(request):
        if request["previous"]:
            return {"tool": "submit"}
        return {"tool": "build", "program": next(programs)}

    result = session.starts(task, root, propose, "scripted", 8, candidates=4)
    if (
        result["status"] != "passed_checks"
        or result["review_shortlist"] != list(range(4))
        or len(result["pairs"]) != 6
    ):
        raise ValueError("incomplete competition")
    grid, _ = session.validate(task)
    candidates = [
        competition._read(root / f"candidate-{i}", r, grid)
        for i, r in enumerate(result["candidates"])
    ]
    counts = Counter()
    for pair in result["pairs"]:
        left, right = candidates[pair["left"]], candidates[pair["right"]]
        reverse = competition.compare(right, left)
        if reverse["relation"] != pair["relation"] or len(pair["settings"]) != len(
            grid
        ):
            raise ValueError("unstable relation")
        for i, (a, b) in enumerate(
            zip(pair["settings"], reverse["settings"], strict=True)
        ):
            field = "iou_upper_bound" if "iou_upper_bound" in a else "iou"
            if not math.isclose(a[field], b[field], rel_tol=1e-8, abs_tol=1e-9):
                raise ValueError("asymmetric overlap")
            if field == "iou_upper_bound":
                x, y = sorted(c[2][i]["volume_mm3"] for c in (left, right))
                if not (
                    x / y <= a[field] < 0.99
                    and 1e-6 < a["symmetric_difference_lower_bound_mm3"] <= y - x
                ):
                    raise ValueError("nonconservative separation")
            counts[field] += 1
    return {
        "pairs": len(result["pairs"]),
        "settings": len(grid),
        "counts": counts,
        "reverse_checked": sum(counts.values()),
    }


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(json.dumps(sweep(Path(tmp) / "competition"), allow_nan=False))
