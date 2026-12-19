"""Offline radius-choice experiment on the pinned CAD-only dimension grids."""

import argparse
import math
from collections import Counter
from pathlib import Path

from .cases import variants
from .invariants import qualify
from .isolation import ROOT
from .local import EPS_MM
from .replication import PUBLISHED, SIZES, matched_decision, published_panels
from .run import attempt, write
from .strict import key, loads

# These design studies permit a choice of radius, not a tolerance relaxation.
# Each setting must still meet its own exact CAD gauges and all common gauges.
STUDIES = {
    "carrier": ("studio", {"radius": "cable"}),
    "axle": ("pilot", {"ream": "shaft"}),
    "bleed": ("pilot", {"ream": "flow"}),
    "rotor": ("pilot", {"left": "inlet", "right": "outlet"}),
}


def choose(levels, current, observation):
    """Increase only the most obstructed port, one allowed increment at a time."""
    if observation["decision"] != "review":
        return None
    deficits = observation["intrusion_mm"]
    if set(deficits) != set(levels) or any(
        type(v) not in (float, int) or not 0 <= v < math.inf for v in deficits.values()
    ):
        raise ValueError("missing or invalid obstruction measurement")
    axis = max(sorted(levels), key=deficits.get)
    if deficits[axis] <= EPS_MM:
        return None
    return next((a for a in alternatives(levels, current) if a["axis"] == axis), None)


def alternatives(levels, current):
    for axis in sorted(levels):
        for radius in sorted(levels[axis]):
            if radius > current[axis]:
                yield {"axis": axis, "radius_mm": radius}


def episode(levels, start, measure):
    """Choose from state t only, then evaluate all feasible one-axis increases."""
    current = dict(start)
    trace = []
    observation = measure(current)
    while True:
        action = choose(levels, current, observation)
        step = {
            "state": current,
            "observation": observation,
            "action": action,
            "branches": [],
        }
        trace.append(step)
        if action is None:
            return trace
        for candidate in alternatives(levels, current):
            state = {**current, candidate["axis"]: candidate["radius_mm"]}
            step["branches"].append(
                {"action": candidate, "state": state, "observation": measure(state)}
            )
        (selected,) = [b for b in step["branches"] if b["action"] == action]
        current, observation = selected["state"], selected["observation"]


def study(family, size, folder, panels):
    source, gauges = STUDIES[family]
    doc = loads((ROOT / source / (family + ".json")).read_bytes())
    qualify(doc)
    grid = {
        key(c["values"]): c for c in variants(doc) if c["kind"] in ("nominal", "probe")
    }
    start = {k: v[0] for k, v in doc["parameters"].items()}
    levels = {k: doc["parameters"][k] for k in gauges}
    folder.mkdir(parents=True, exist_ok=False)
    cache = {}

    def measure(values):
        case = grid[key(values)]
        child = case["child"]
        if child not in cache:
            row = attempt(case, folder, 60, size, True)
            decision = matched_decision(panels, case, row)
            if decision == "not_replicated":
                raise ValueError("baseline did not match pinned evidence")
            regions = (
                (row.get("mesh") or {})
                .get("audit", {})
                .get("local", {})
                .get("regions", {})
            )
            cache[child] = {
                "child": child,
                "cad": row["status"],
                "decision": decision,
                "intrusion_mm": {
                    axis: regions.get(name, {}).get("radial_intrusion_mm")
                    for axis, name in gauges.items()
                },
                "elements": (row.get("mesh") or {}).get("elements"),
                "mesh_sha256": row.get("mesh_sha256"),
            }
        return cache[child]

    return {
        "family": family,
        "size_mm": size,
        "contract": grid[key(start)]["contract"],
        "permitted_radii_mm": levels,
        "gauges": gauges,
        "trace": episode(levels, start, measure),
    }


def summarize(episodes):
    decisions = Counter()
    comparisons = steps = contrasts = 0
    children = set()
    for ep in episodes:
        trace = ep["trace"]
        decisions[trace[-1]["observation"]["decision"]] += 1
        steps += len(trace) - 1
        for step in trace:
            children.add((ep["size_mm"], step["observation"]["child"]))
            options = step["branches"]
            for b in options:
                children.add((ep["size_mm"], b["observation"]["child"]))
            valid = [
                b["observation"]["decision"]
                for b in options
                if b["observation"]["cad"] == "pass"
            ]
            comparisons += len(valid) >= 2
            contrasts += "replicated_screen" in valid and "review" in valid
    return {
        "episodes": len(episodes),
        "distinct_panels": len(children),
        "moves": steps,
        "terminal_decisions": dict(decisions),
        "multiple_cad_passing_increases": comparisons,
        "screen_vs_review_increases": contrasts,
    }


def run(root):
    panels = published_panels()
    root.mkdir(parents=True, exist_ok=False)
    episodes = [study(f, h, root / f / str(h), panels) for f in STUDIES for h in SIZES]
    report = {
        "development_only": True,
        "paid_enabled": False,
        "panel_sha256": PUBLISHED,
        "policy": "largest-intrusion-next-radius-v1",
        "episodes": episodes,
        "summary": summarize(episodes),
    }
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    print(run(parser.parse_args().output)["summary"])
