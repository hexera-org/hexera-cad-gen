"""Offline comparison of equivalent sequential and batched public CAD previews."""

import argparse
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from data_gen.cad import session
from data_gen.isolation import ROOT
from data_gen.strict import key, loads


def workload():
    example = loads((ROOT / "examples/offset-bore.json").read_bytes())
    public = {
        "brief": "Measure the bore at four public radii.",
        "bounds": example["bounds"],
        "parameters": {"radius": [2, 2.5, 3, 3.5]},
    }
    calls = [
        {"tool": "inspect", "values": {"radius": r}, "faces": {"kind": "Cylinder"}}
        for r in public["parameters"]["radius"]
    ]
    return public, example["program"], example["regions"], calls


def trial(folder, batched):
    public, program, regions, calls = workload()
    actions = [{"tool": "build", "program": program}]
    if batched:
        actions.append({"tool": "batch", "regions": regions, "calls": calls})
    else:
        actions.extend({**c, "regions": regions} for c in calls)
    actions.append({"tool": "submit"})
    sizes = []
    timestamps = []

    def propose(request):
        timestamps.append(perf_counter())
        sizes.append(
            len(json.dumps(request, allow_nan=False, separators=(",", ":")).encode())
        )
        return actions[len(sizes) - 1]

    record, chosen = session.draft(public, folder, propose, "scripted", len(actions))
    if record["status"] != "submitted" or chosen != program:
        raise ValueError("failed to freeze the original program")
    evidence = []
    for i in range(len(calls)):
        root = folder / "turn-2" / f"call-{i}" if batched else folder / f"turn-{i + 2}"
        report = loads((root / "preview/report.json").read_bytes())
        if (
            report["status"] != "fail"
            or report["checks"]["region:pin"]["status"] != "fail"
        ):
            raise ValueError("expected the offset-bore control to fail the pin gauge")
        evidence.append(key(report))
    return {
        "seconds": timestamps[-1] - timestamps[1],
        "author_turns": len(sizes),
        "request_bytes": sum(sizes),
    }, evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5, choices=range(1, 21))
    args = parser.parse_args()
    results = {"sequential": [], "batched": []}
    with TemporaryDirectory() as tmp:
        for i in range(args.repeats):
            reference = None
            for name in list(results)[:: 1 if i % 2 == 0 else -1]:
                metrics, evidence = trial(Path(tmp) / f"{name}-{i}", name == "batched")
                if reference is not None and evidence != reference:
                    raise ValueError("worker reports differ")
                reference = evidence
                results[name].append(metrics)
    summary = {
        name: {k: median(row[k] for row in rows) for k in rows[0]}
        for name, rows in results.items()
    }
    print(
        json.dumps(
            {
                "repeats": args.repeats,
                "matched_reports": args.repeats * 4,
                "medians": summary,
                "preview_speedup": summary["sequential"]["seconds"]
                / summary["batched"]["seconds"],
            },
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
