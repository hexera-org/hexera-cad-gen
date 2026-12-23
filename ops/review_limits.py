"""Measure small-deviation sensitivity without changing the reviewer contract."""

import argparse
import json
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import critic
from data_gen.run import write
from data_gen.strict import key
from ops import review_trials as trials


def deviations(sizes):
    for size in sizes:
        yield "flange", size, "misplaced", ["z", 17, size, -1, 10, 3]
        yield "bracket", size, "wrong_size", ["y", 24, 19, 21, 8, 5 - size / 2]
        yield (
            "fork",
            size,
            "wrong_size",
            ["box", 10 - size / 2, 18, -1, 12 + size, 31, 12],
        )
        yield (
            "sleeve",
            size,
            "wrong_size",
            ["box", 7, -4 - size / 2, 24, 13, 8 + size, 13],
        )
    for thickness in (0.8, 1.2, 2, 3):
        yield "fork", thickness, "blocked", ["box", 10, 18, thickness, 12, 31, 12]
        yield "bracket", thickness, "blocked", ["y", 24, 19, 21, 7 - thickness, 5]
    for name, part in trials.parts().items():
        yield name, 0, "keep", part["cuts"][0]


def run(root, script, sizes):
    if (
        not 1 <= len(sizes) <= 8
        or len(set(sizes)) != len(sizes)
        or not all(0.01 <= s <= 2 for s in sizes)
    ):
        raise ValueError("expect 1..8 distinct 0.01..2 mm deviations")
    root.mkdir(mode=0o700)
    cases = list(deviations(sizes))
    secrets.SystemRandom().shuffle(cases)
    write(root / "private.json", cases)
    reviewer = critic.Reviewer(script, root / "private.json", [])
    rows = []
    with (root / "predictions.jsonl").open("x") as stream:
        for i, (name, _, _, cut) in enumerate(cases):
            part = trials.parts()[name]
            public = {
                "brief": part["brief"],
                "parameters": {},
                "bounds": part["bounds"],
            }
            record = {"values": {}, "adapter_sha256": reviewer.digest}

            def render(folder, _, part=part, cut=cut):
                trials.preview(part, cut, folder)

            critic.review(public, root / f"trial-{i}", reviewer, record, render, [])
            print(json.dumps(record), file=stream, flush=True)
            rows.append(record)
    for i, (row, (name, size, want, _)) in enumerate(zip(rows, cases, strict=True)):
        part = trials.parts()[name]
        with TemporaryDirectory() as tmp:
            target = trials.build(part, part["cuts"][0], Path(tmp) / "target")
            residual = trials.delta(root / f"trial-{i}/preview/part.step", target, {})[
                "symmetric_difference_mm3"
            ]
        if (residual == 0) != (want == "keep"):
            raise ValueError("invalid sensitivity fixture")
        row.update(expected=want, family=name, size_mm=size, residual_mm3=residual)
    summary = trials.reviewer_summary(rows)
    groups = {
        str(size): trials.reviewer_summary(
            [r for r in rows if r["size_mm"] == size and r["expected"] != "blocked"]
        )
        for size in sizes
    }
    groups["blocked"] = trials.reviewer_summary(
        [r for r in rows if r["expected"] == "blocked"]
    )
    write(
        root / "score.json",
        {
            "summary": summary,
            "rows": rows,
            "by_deviation": groups,
            "cases_id": key(cases),
            "adapter_sha256": reviewer.digest,
        },
    )
    return summary, groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--reviewer", required=True, type=Path)
    parser.add_argument("--sizes", type=float, nargs="+", default=[0.2, 0.5, 0.8, 1.5])
    args = parser.parse_args()
    summary, groups = run(args.directory, args.reviewer, args.sizes)
    print(
        json.dumps(
            {
                "summary": summary,
                "detected": {k: v["detected"] for k, v in groups.items()},
            }
        )
    )
    return int(summary["unavailable"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
