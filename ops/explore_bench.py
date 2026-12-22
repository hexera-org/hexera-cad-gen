"""Compare serialized and concurrent scheduling of the same public design search."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from data_gen.cad import explore, session
from data_gen.isolation import ROOT
from data_gen.strict import key, loads


def workload():
    sample = loads((ROOT / "examples/nurbs.json").read_bytes())
    public = {
        "brief": "Vary a transition around a protected axial core and leave room for a side interface.",
        "bounds": sample["bounds"],
        "parameters": {"waist": [12, 11, 10], "shift": [2, 1]},
    }
    # Same protected core and relief for rational, guided, ruled and prismatic designs.
    frame = [0, 0, 0, 0, 0, 1, 1, 0, 0]
    stations = [
        0,
        -18,
        -12,
        18,
        -12,
        18,
        12,
        -18,
        12,
        18,
        "=shift-waist",
        -8,
        "=shift+waist",
        -8,
        "=shift+waist",
        8,
        "=shift-waist",
        8,
        36,
        -10,
        -9,
        10,
        -9,
        10,
        9,
        -10,
        9,
    ]
    shapes = [
        sample["program"][0]["shape"],
        [
            "skin",
            *frame,
            6,
            3,
            1,
            1,
            3,
            0,
            0,
            1,
            0,
            -18,
            -12,
            18,
            -12,
            18,
            6,
            6,
            14,
            -6,
            14,
            -18,
            6,
            18,
            "=shift-waist",
            -9,
            "=shift+waist",
            -9,
            "=shift+waist",
            5,
            5,
            11,
            -5,
            11,
            "=shift-waist",
            5,
            36,
            -11,
            -8,
            11,
            -8,
            11,
            6,
            4,
            10,
            -4,
            10,
            -11,
            6,
        ],
        ["loft", *frame, 4, *stations],
    ]
    programs = [[{"id": "transition", "op": "add", "shape": s}] for s in shapes]
    programs.append(
        [
            {"id": "base", "op": "add", "shape": ["box", -18, -12, 0, 36, 24, 6]},
            {
                "id": "stem",
                "op": "add",
                "shape": ["box", "=shift-waist", -8, 5, "=2*waist", 16, 31],
            },
        ]
    )
    return public, {
        "tool": "explore",
        "programs": programs,
        "regions": sample["regions"],
    }


def trial(root, workers):
    public, action = workload()
    requests = []
    actions = [action, {"tool": "promote", "turn": 1, "index": 0}, {"tool": "submit"}]

    def propose(request):
        requests.append(perf_counter())
        return actions[len(requests) - 1]

    def executor(max_workers):
        return ThreadPoolExecutor(max_workers=min(workers, max_workers))

    with patch.object(explore, "ThreadPoolExecutor", executor):
        record, chosen = session.draft(public, root, propose, "scripted", len(actions))
    observation = loads((root / "turn-1/observation.json").read_bytes())
    if (
        record["status"] != "submitted"
        or chosen != action["programs"][0]
        or observation["measurements"] != 12
        or not all(r["status"] == "pass" for r in observation["candidates"])
    ):
        raise ValueError(f"unexpected exploration: {observation}")
    reports = [
        key(loads(path.read_bytes())) for path in sorted(root.rglob("report.json"))
    ]
    if len(reports) != 15:
        raise ValueError("incomplete exploration or promotion")
    return requests[1] - requests[0], (reports, observation, key(chosen))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5, choices=range(1, 21))
    repeats = parser.parse_args().repeats
    times = {1: [], 4: []}
    with TemporaryDirectory() as tmp:
        for i in range(repeats):
            reference = None
            for workers in (1, 4) if i % 2 == 0 else (4, 1):
                elapsed, evidence = trial(Path(tmp) / f"{i}-{workers}", workers)
                if reference is not None and reference != evidence:
                    raise ValueError("serial and parallel evidence disagree")
                reference = evidence
                times[workers].append(elapsed)
    serial, parallel = map(median, times.values())
    print(
        json.dumps(
            {
                "repeats": repeats,
                "matched_reports": repeats * 15,
                "serial_seconds": serial,
                "parallel_seconds": parallel,
                "exploration_speedup": serial / parallel,
                "frontier": evidence[1]["frontier"],
            }
        )
    )


if __name__ == "__main__":
    main()
