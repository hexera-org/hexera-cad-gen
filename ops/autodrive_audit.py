"""Post-ranking diagnostics: exact rocker box, section geometry and tolerance headroom."""

import argparse
import json
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, fourbar
from data_gen.isolation import ENV, kernel
from data_gen.strict import key, loads

from . import autodrive_repair as repair
from . import autodrive_review as review


def rocker_margin(bounds, center, angles, pitch):
    """Continuous box extrema for a monotone rocker, independent of drive sampling."""
    lo, hi = map(math.radians, angles)
    if not -math.pi < lo < 0 < hi < math.pi:
        raise ValueError("invalid rocker stroke")
    margins = [bounds[2] + 18, 18 - bounds[5]]
    for x in bounds[0::3]:
        for y in bounds[1::3]:
            dx, dy = x - center[0], y - center[1]
            phase = math.atan2(dy, dx)
            radius = math.hypot(dx, dy)
            candidates = [phase + lo, phase + hi] + [
                i * math.pi / 2
                for i in range(-4, 5)
                if phase + lo < i * math.pi / 2 < phase + hi
            ]
            for t in candidates:
                u = center[0] + radius * math.cos(t)
                v = center[1] + radius * math.sin(t)
                margins.extend([u + 30, pitch + 42 - u, v + 62, 62 - v])
    return min(margins)


def section(raw, center, normal):
    request = {"sha256": attachment.digest(raw), "center_mm": center, "normal": normal}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "link.step").write_bytes(raw)
        subprocess.run(
            kernel(
                root, "cad.section_inertia_worker", attachment.encode(request).decode()
            ),
            env=ENV,
            check=True,
            timeout=30,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        row = loads(critic._artifact(root, "section.json"))
    if (
        row["request_id"] != key(request)
        or not row["area_mm2"] > 0
        or not row["in_plane_bending_i_mm4"] > 0
        or abs(
            sum(
                (x - y) * n
                for x, y, n in zip(row["centroid_mm"], center, normal, strict=True)
            )
        )
        > 1e-5
    ):
        raise ValueError("invalid transverse section")
    return row


def inspect(folder, pitch, case):
    r = loads(critic._artifact(folder, "product.json"))
    if key(r) != case["product_id"]:
        raise ValueError("changed product evidence")
    m = r["motion"]
    a, b, c, d = m["metrics"]["axes_mm"]
    angles = m["summary"]["output_deg"]
    exact = rocker_margin(r["members"]["horn"]["bounds"], d, angles, pitch)
    if exact + 1e-6 < case["margins_mm"]["horn"]:
        raise ValueError("inconsistent envelope bound")
    # Independently test whether the measured equal-length link pairs
    # constitute a parallelogram and reproduce the 1:1 angular relation.
    parallel = math.dist([b[0] - a[0], b[1] - a[1]], [c[0] - d[0], c[1] - d[1]]) < 1e-6
    if parallel:
        for i in range(-250, 251):
            theta = math.radians(i / 10)
            pose = fourbar.solve(m["metrics"], theta)
            if abs(pose["rocker"] - theta) > 1e-7 or abs(pose["coupler"]) > 1e-7:
                raise ValueError("inconsistent parallelogram")
    sections = {}
    for plate, x, y in (("lever", a, b), ("rod", b, c), ("horn", d, c)):
        raw = critic._artifact(folder, f"{plate}/model.step")
        member = r["members"][plate]
        if attachment.digest(raw) != member["step_sha256"]:
            raise ValueError("changed section member")
        z, Z = member["bounds"][2::3]
        mid = [(x[0] + y[0]) / 2, (x[1] + y[1]) / 2, (z + Z) / 2]
        length = math.dist(x, y)
        normal = [(y[0] - x[0]) / length, (y[1] - x[1]) / length, 0]
        sections[plate] = section(raw, mid, normal)
    gaps = [v["nominal_gap_mm"] for v in m["journals"]]
    return {
        "parallelogram": parallel,
        "exact_rocker_box_margin_mm": exact,
        "sections": sections,
        "tight_side_allowance_mm": max(0, min(gaps) - 0.16),
        "minimum_radial_gap_mm": min(gaps),
    }


def run(root, *, replay=False):
    answers, initial = review.restore(root)
    updated = repair.revised(root)
    final = loads(critic._artifact(root, "revised/review.json"))
    if (
        final["answers_id"] != key(updated)
        or final["plan_id"] != initial["plan_id"]
        or final["ranking"] != review.rank(final["cases"])
    ):
        raise ValueError("inconsistent final ranking")
    rows = {}
    for stage, report in (("initial", initial), ("revised", final)):
        for tag, row in report["cases"].items():
            i, pitch = map(int, tag.split("-"))
            folder = root / stage / tag
            recipe = loads(critic._artifact(folder, "recipe.json"))
            if key(recipe) != key((answers if stage == "initial" else updated)[i]):
                raise ValueError("unbound drawing")
            rows[f"{stage}-{tag}"] = inspect(folder, pitch, row)
    raw = attachment.encode(rows)
    if replay:
        if critic._artifact(root, "audit.json") != raw:
            raise ValueError("changed section diagnostics")
    else:
        with (root / "audit.json").open("xb") as handle:
            handle.write(raw)
    return {"audit_id": key(rows), "cases": len(rows), "replayed": replay}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.root, replay=args.replay)))
