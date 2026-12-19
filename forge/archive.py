"""Verify a complete campaign and bundle its compact evidence, not worker logs."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .cases import variants
from .run import summarize


def archive(run, output):
    manifest = json.loads((run / "manifest.json").read_text())
    cases = [c for d in manifest["documents"] for c in variants(d)]
    rows = [json.loads(line) for line in (run / "rows.jsonl").read_text().splitlines()]
    if (
        cases != manifest["cases"]
        or len(cases) != len(rows)
        or len({c["id"] for c in cases}) != len(cases)
    ):
        raise ValueError("incomplete or altered manifest")
    files = ["manifest.json", "rows.jsonl", "summary.json"]
    for case, row in zip(cases, rows, strict=True):
        if any(
            row[k] != case[k]
            for k in ("id", "family", "parent", "child", "contract", "kind", "target")
        ):
            raise ValueError("row does not match planned intervention")
        name = row["id"]
        if row.get("step_sha256"):
            step = f"{name}/part.step"
            if sha256((run / step).read_bytes()).hexdigest() != row["step_sha256"]:
                raise ValueError(f"STEP hash mismatch in {name}")
            files.append(step)
        elif row["status"] != "unverified":
            raise ValueError(f"missing STEP evidence in {name}")
        if row.get("mesh"):
            files.append(f"{name}/part.msh")
        elif manifest["mesh_size"] and row["status"] == "pass" and not row.get("error"):
            raise ValueError(f"missing mesh evidence in {name}")
    if json.loads((run / "summary.json").read_text()) != summarize(rows):
        raise ValueError("summary does not match rows")
    hashes = {f: sha256((run / f).read_bytes()).hexdigest() for f in files}
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as bundle:
        for f in files:
            bundle.write(run / f, f)
        bundle.writestr(
            "sha256.json", json.dumps(hashes, indent=2, sort_keys=True) + "\n"
        )
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(f"Packed {archive(args.run, args.output)} files plus SHA-256 manifest.")
