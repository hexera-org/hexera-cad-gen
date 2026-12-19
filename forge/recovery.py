"""Check mesh-only recovery on identical STEP payloads, never change CAD to fix a mesh."""

import argparse
from hashlib import sha256
from pathlib import Path

from .recheck import step_payload
from .replication import ARMS, SIZES, decision, observe, placed, population, summarize
from .run import write
from .strict import key, loads


def verify(root):
    return verify_cases(root, list(population()), SIZES)


def verify_cases(root, cases, sizes):
    plan = loads((root / "plan.json").read_bytes())
    panels = list(map(loads, (root / "panels.jsonl").read_bytes().splitlines()))
    report = loads((root / "report.json").read_bytes())
    if (
        key(cases) != plan["population"]
        or key(plan["arms"]) != key(list(ARMS.items()))
        or plan["sizes_mm"] != list(sizes)
        or report != {**summarize(panels), "plan": key(plan), "evidence": key(panels)}
    ):
        raise ValueError("replication evidence mismatch")
    jobs = [(case, size) for size in sizes for case in cases]
    for (case, size), panel in zip(jobs, panels, strict=True):
        if (
            panel["case"] != case["id"]
            or panel["size_mm"] != size
            or panel["decision"] != decision(panel["trials"])
            or any(panel[k] != case[k] for k in ("parent", "child", "contract"))
        ):
            raise ValueError("unpaired replication panel")
        for trial in panel["trials"]:
            arm = trial["arm"]
            folder = root / str(size) / arm / case["id"]
            expected = placed(case, arm)
            request = {
                "case": {k: expected[k] for k in ("steps", "values", "spec")},
                "mesh_size": size,
                "research": True,
            }
            if ARMS[arm] != 1:
                request["seed"] = ARMS[arm]
            if key(loads((folder / "input.json").read_bytes())) != key(request):
                raise ValueError("incorrect placement or seed")
            row = loads((folder / "result.json").read_bytes())
            if row["gmsh"] != plan["gmsh"] or key(
                observe(case, size, arm, {**case, **row})
            ) != key(trial):
                raise ValueError("changed measurement")
            for field, suffix in [("mesh_sha256", "msh"), ("step_sha256", "step")]:
                if (
                    trial[field]
                    and sha256((folder / ("part." + suffix)).read_bytes()).hexdigest()
                    != trial[field]
                ):
                    raise ValueError("changed artifact")
    return panels


def recover(root):
    panels = verify(root)
    index = {(p["case"], p["size_mm"]): p for p in panels}
    rows = []
    for p in panels:
        if (
            p["trials"][0]["eligibility"] != "screened"
            or p["decision"] == "replicated_screen"
        ):
            continue
        name = p["case"]
        size = p["size_mm"]
        fine = index[name, min(SIZES)]
        if size <= min(SIZES) or any(
            fine[k] != p[k] for k in ("parent", "child", "contract")
        ):
            raise ValueError("no matched finer resolution")
        for arm in ARMS:

            def payload(h, placement=arm, case=name):
                return step_payload(
                    (root / str(h) / placement / case / "part.step").read_bytes()
                )

            if payload(size) != payload(min(SIZES)):
                raise ValueError("geometry changed during mesh intervention")
        rows.append(
            {
                "case": name,
                "from_mm": size,
                "to_mm": min(SIZES),
                "initial": p["decision"],
                "refined": fine["decision"],
                "baseline_elements": p["trials"][0]["elements"],
                "refined_elements": fine["trials"][0]["elements"],
            }
        )
    return {"panels": key(panels), "coarse_passes_not_replicated": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    result = recover(args.input)
    write(args.input / "recovery.json", result)
    print(result)
