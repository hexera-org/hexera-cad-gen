"""Post-score audit: projection aliases and orthogonal sections of measured changes."""

from data_gen.cad import attachment, critic, paired, slices
from data_gen.strict import key

from . import assembly_vision as av
from . import plate_pilot
from .production_metadata import HOLD
from .vehicle_checks import require


def targets(delta, stations, blocked, thickness):
    # Centering on a centroid can miss annular material. Include XY, YZ and
    # XZ in each row; the point is a view target, not a material witness.
    queries = []
    for sign in ("added", "removed"):
        piece = delta[sign]
        if piece["pieces"]:
            queries.append(
                {
                    "focus_mm": piece["largest_centroid_mm"],
                    "width_mm": max(thickness + 1, 8),
                }
            )
    for i in blocked:
        if len(queries) >= 3:
            break
        x, y = stations[i]
        if not any(
            (q["focus_mm"][0] - x) ** 2 + (q["focus_mm"][1] - y) ** 2 < 2.25**2
            for q in queries
        ):
            queries.append(
                {"focus_mm": [x, y, -thickness / 2], "width_mm": thickness + 1}
            )
    # Keep the overview, then aim for eight samples across thin horizontal
    # residuals. The bounding box is a scale hint, not a thickness certificate.
    for sign in ("added", "removed"):
        bounds = delta[sign].get("largest_bounds_mm")
        if bounds and len(queries) < 3:
            depth = bounds[5] - bounds[2]
            if 0 < depth < max(thickness + 1, 8) / slices.SIDE:
                queries.append(
                    {
                        "focus_mm": delta[sign]["largest_centroid_mm"],
                        "width_mm": max(0.01, depth * slices.SIDE / 8),
                    }
                )
    return queries


def detail(source, candidate, hashes, delta, points, blocked, t):
    queries = targets(delta, points, blocked, t)
    if not queries:
        return None, None
    return paired._render(source, candidate, hashes, queries)


def audit(rows):
    initial = {r["input_id"] for r in rows if r["split"] == "initial"}
    unique = {}
    for row in rows:
        ident = row["input_id"]
        if row["split"] == "transfer" and ident not in initial:
            if ident in unique:
                require(
                    unique[ident]["target"] == row["target"], "ambiguous sweep target"
                )
            unique[ident] = row
    new = list(unique.values())
    return {
        "novel_transfer_inputs": len(new),
        "reused_from_initial": sum(
            r["split"] == "transfer" and r["input_id"] in initial for r in rows
        ),
        "novel_ranked_hits": {
            m: sum([r["ranked"][m]] == r["target"] for r in new)
            for m in rows[0]["ranked"]
        },
        "distinct_inputs": len({r["input_id"] for r in rows}),
    }


def run(package, pilot, *, verify=False):
    root = package / "PlatePilot"
    rows = []
    for label, design in pilot["designs"].items():
        folder = root / label
        source = package / label / "plate.step"
        reference = av.pixels(critic._artifact(folder, "source-sweep.png"))
        for case in design["cases"]:
            stem = case["stem"]
            candidate = folder / (stem + ".step")
            img = av.pixels(critic._artifact(folder, stem + "-sweep.png"))
            raw = reference.tobytes() + img.tobytes()
            record = {
                "design": label,
                "stem": stem,
                "split": case["split"],
                "input_id": attachment.digest(raw),
                "ranked": {
                    m: v["neighborhood"]["station"]
                    for m, v in case["predictions"]["sweep"].items()
                },
                "target": [i for i, _ in case["edits"]],
            }
            if case["split"] == "transfer":
                require(len(record["target"]) == 1, "expected single transfer change")
            hashes = [design["request"]["sha256"], case["sha256"]]
            report, png = detail(
                source,
                candidate,
                hashes,
                case["delta"],
                design["stations_mm"],
                case["blocked_stations"],
                design["request"]["profile"][2],
            )
            if report:
                name = stem + "-detail.png"
                plate_pilot.save_or_check(folder / name, png, verify)
                record["section"] = {**report, "image": name}
            rows.append(record)
    result = {
        "schema": "hexera/plate-depth/1",
        **HOLD,
        "pilot_id": key(pilot),
        "scope": "Post-score geometry targets. No model credit. Distinct input pairs are not independent designs.",
        "audit": audit(rows),
        "rows": rows,
    }
    plate_pilot.save_or_check(root / "depth.json", attachment.encode(result), verify)
    return result
