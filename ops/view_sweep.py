"""Compare camera coverage, not defect recall, using unchanged STEP inputs."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from data_gen.cad.viewport import inspect


def compare(step, folder):
    folder.mkdir()
    results = {}
    digest = None
    mesh = None
    for preset in ("legacy", "axis", "oblique"):
        report, image = inspect(step, {"preset": preset}, expected=digest)
        digest = report["step_sha256"]
        if mesh is not None and mesh != report["mesh_sha256"]:
            raise ValueError("different tessellation or face ordering")
        mesh = report["mesh_sha256"]
        results[preset] = report["coverage"]
        (folder / f"{preset}.json").write_text(json.dumps(report, indent=2))
        (folder / f"{preset}.png").write_bytes(image)
    if len({v["total_faces"] for v in results.values()}) != 1:
        raise ValueError("inconsistent face count")
    row = {
        "step_sha256": digest,
        "faces": results["axis"]["total_faces"],
        **{k: v["resolved_faces"] for k, v in results.items()},
    }
    for key, names in [("combined", ["axis", "oblique"]), ("all", list(results))]:
        if not any(results[k]["truncated"] for k in names):
            unresolved = set.intersection(
                *(set(results[k]["weak_ids"] + results[k]["unseen_ids"]) for k in names)
            )
            row[key] = row["faces"] - len(unresolved)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("steps", type=Path, nargs="+")
    args = parser.parse_args()
    args.directory.mkdir(mode=0o700)

    def one(item):
        i, step = item
        try:
            return compare(step, args.directory / str(i))
        except (ValueError, OSError):
            return {"status": "unavailable"}

    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(one, enumerate(args.steps)))
    (args.directory / "results.json").write_text(json.dumps(rows, indent=2))
    good = [row for row in rows if "all" in row]
    print(
        json.dumps(
            {
                "requested": len(rows),
                "comparable": len(good),
                **{
                    k: sum(row[k] for row in good)
                    for k in ("faces", "legacy", "axis", "oblique", "combined", "all")
                },
            }
        )
    )
    return int(len(good) != len(rows))


if __name__ == "__main__":
    raise SystemExit(main())
