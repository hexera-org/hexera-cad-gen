"""Measure the fixed V13 development population; never dispatch a provider call."""

import argparse
from pathlib import Path

import gmsh

from .archive import archive
from .branches import LEVELS, forks, population
from .invariants import qualify
from .isolation import ROOT
from .recovery import verify_cases
from .replication import ARMS, run_cases
from .run import campaign, write
from .strict import key


def protocol():
    designs = list(population())
    return {
        "version": 13,
        "development_only": True,
        "paid_enabled": False,
        "physical_validation": False,
        "gmsh": gmsh.__version__,
        "sizes_mm": list(LEVELS),
        "arms": list(ARMS.items()),
        "selection": "exhaustive; solve baseline only on replicated screens",
        "displacement_degrees": [1, 2],
        "timeout_s": {"geometry_mesh": 60, "cross_solve": 150},
        "designs": [{"document": doc, "setup": setup} for doc, setup, _ in designs],
        "edges": [
            [p["child"], c["child"]]
            for doc, _, cases in designs
            for p, options in forks(doc, cases)
            for c in options
        ],
        "population": key([c for _, _, cases in designs for c in cases]),
        "source": {
            str(p.relative_to(ROOT)): key(p.read_text())
            for p in [
                *(ROOT / "forge").glob("*.py"),
                ROOT / "elasticity.py",
                ROOT / "generate.py",
                ROOT / "designs.py",
            ]
        },
    }


def generate(root, workers):
    plan = protocol()
    root.mkdir(parents=True, exist_ok=False)
    write(root / "plan.json", plan)
    docs = [record["document"] for record in plan["designs"]]
    for doc in docs:
        qualify(doc)
    cases = [c for _, _, group in population() for c in group]
    folder = root / "placements"
    print(run_cases(folder, workers, cases, LEVELS)["panel"], flush=True)
    verify_cases(folder, cases, LEVELS)
    for size in LEVELS:
        path = root / str(size)
        counts = campaign(docs, path, workers, 60, size, True)["outcomes"]
        print(size, counts, archive(path, root / f"{size}.zip"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    generate(args.output, args.workers)
