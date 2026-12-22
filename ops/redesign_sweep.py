"""Exercise generated pocket edits and scope vetoes in all six stock directions."""

import argparse
import json
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import session
from tests.test_integrity import features
from tests.test_reach import SPLIT
from tests.test_redesign import ISLAND, action


def cases(seed):
    rng = random.Random(seed)
    for i in range(3):
        for sign in (1, -1):
            for kind in ("round", "split", "island", "veto"):
                low = [rng.randrange(-32, 33) for _ in range(3)]
                depth = rng.randrange(4, 11)
                yield kind, i, sign, low, depth


def check(case):
    kind, i, sign, low, depth = case
    bounds = [*low, *(v + 48 for v in low)]
    axis = [0, 0, 0]
    axis[i] = sign
    u = [0, 0, 0]
    u[(i + 1) % 3] = 1
    origin = [v + 5 for v in low]
    origin[i] = low[i] + (48 - depth if sign > 0 else depth)
    if sign < 0:
        origin[(i + 2) % 3] += 32
    rect = [4, 2, 2, 26, 2, 26, 16, 2, 16]
    outline = {"island": ISLAND[5:], "split": SPLIT[5:]}.get(kind, rect)
    profile = ["profile3d", *origin, depth + 1, *axis, *u, *outline]
    base = features(["box", *low, 48, 48, 48], profile)
    query = action(0.99 if kind == "island" else 1)
    query["discover_access"]["tools"] = [
        {**query["discover_access"]["tools"][0], "stickout_mm": 16}
    ]
    for region, offset in zip(query["regions"], (-2, 1), strict=True):
        start = origin.copy()
        start[i] += offset * sign - int(sign < 0)
        start[(i + 1) % 3] += 5
        start[(i + 2) % 3] += sign * 5 - int(sign < 0)
        region["shape"] = ["box", *start, 1, 1, 1]
    query["change_windows"] = (
        [["box", *low, 48, 48, 48]] if kind != "veto" else [["box", *low, 1, 1, 1]]
    )
    with TemporaryDirectory() as tmp:
        chosen, result = session.act(
            query, base, {"parameters": {}, "bounds": bounds}, Path(tmp)
        )
    selected = result["selected"]
    trials = result["trials"]
    if kind == "veto":
        valid = (
            chosen == base
            and not selected
            and len(trials) == 4
            and all(
                t.get("failed") == ["change_windows"]
                and t["settings"][0]["outside_mm3"] > 0
                for t in trials[1:]
            )
        )
    else:
        valid = selected == (2 if kind == "split" else 1) and chosen != base
        if valid:
            floor = trials[selected]["settings"][0]
            removed = {"island": 4 * 1.2, "split": 6 * 2.2, "round": 0}[kind] * depth
            valid = (
                floor["side"] == "xyz"[i] + ("max" if sign > 0 else "min")
                and floor["entries"] == 1
                and floor["outside_mm3"] == 0
                and math.isclose(floor["removed_mm3"], removed, abs_tol=1e-7)
            )
            if kind != "split":
                added = (4 - math.pi) * 2.05**2 * depth if kind == "round" else removed
                valid = valid and math.isclose(floor["added_mm3"], added, abs_tol=1e-7)
    return (kind, None) if valid else ("unexpected", {"case": case, "report": result})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=72247)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(check, cases(args.seed)))
    errors = [r for _, r in rows if r]
    print(
        json.dumps(
            {
                "seed": args.seed,
                "counts": Counter(k for k, _ in rows),
                "unexpected": errors,
            },
            allow_nan=False,
        )
    )
    raise SystemExit(int(bool(errors)))
