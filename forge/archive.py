"""Verify a complete campaign and bundle its compact evidence, not worker logs."""

import argparse
import json
import math
import tempfile
from hashlib import sha256
from os import link
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .cases import batch_identity, variants
from .inspect import verdict
from .mesh import CENTROID_LIMIT, VOLUME_LIMIT
from .run import summarize
from .strict import loads


def check_evidence(case, row, mesh_size, version=3):
    """Reject incomplete or conflicting labels even if a summary was regenerated."""
    error = row.get("error")
    if error:
        stage = error["stage"]
        if (
            stage not in ("worker", "build", "validate", "mesh")
            or not error["reason"]
            or row.get("mesh") is not None
        ):
            raise ValueError("inconsistent failure evidence")
        if stage != "mesh":
            if row["status"] != "unverified" or row.get("checks"):
                raise ValueError("failed operation reported a verdict")
            return
        if mesh_size is None or row["status"] != "pass":
            raise ValueError("unexpected meshing attempt")
    spec = case["spec"]
    structural = {"roundtrip", "single_solid", "closed_incidence"}
    required = structural | {"effective_steps", "envelope"}
    required.update("region:" + r["id"] for r in spec["regions"])
    required.update("openings:" + s for s in spec.get("openings", {}))
    if "topology" in spec:
        required.add("topology")
    checks = row.get("checks", {})
    if set(checks) != required or any(
        c.get("status") not in ("pass", "fail", "unverified") for c in checks.values()
    ):
        raise ValueError("missing or unknown validation checks")
    if (
        verdict(checks) != row["status"]
        or verdict({k: checks[k] for k in structural}) != row["structure"]
    ):
        raise ValueError("inconsistent CAD verdict")
    if not row.get("step_sha256") or not row.get("facts") or not row.get("before"):
        raise ValueError("missing geometry evidence")
    trace = row.get("trace", [])
    if len(trace) != len(case["steps"]) or any(
        any(t.get(k) != s[k] for k in s)
        for t, s in zip(trace, case["steps"], strict=True)
    ):
        raise ValueError("trace does not match planned steps")
    if not math.isclose(
        trace[-1]["volume_mm3"], row["before"]["volume_mm3"], rel_tol=1e-7
    ):
        raise ValueError("trace volume does not match solid")
    expected_mesh = mesh_size is not None and row["status"] == "pass" and not error
    if expected_mesh != bool(row.get("mesh")) or expected_mesh != bool(
        row.get("mesh_sha256")
    ):
        raise ValueError("missing or unexpected mesh evidence")
    if expected_mesh:
        m = row["mesh"]
        if not (
            m["nodes"] > 0
            and m["elements"] > 0
            and m["volume_mm3"] > 0
            and 0 < m["min_sicn"] <= m["p01_sicn"] <= 1.000001
        ):
            raise ValueError("invalid mesh evidence")
        if version >= 3:
            check_mesh_audit(m, row["facts"])


def check_mesh_audit(mesh, cad):
    audit = mesh.get("audit")
    if not audit or not isinstance(audit, dict):
        raise ValueError("missing mesh audit")
    delta = abs(audit["signed_volume_mm3"] / cad["volume_mm3"] - 1)
    bounds = cad["bounds"]
    center = math.dist(audit["centroid_mm"], cad["center_mm"]) / math.dist(
        bounds[:3], bounds[3:]
    )
    status = "pass" if delta <= VOLUME_LIMIT and center <= CENTROID_LIMIT else "review"
    if not (
        audit["volume_limit"] == VOLUME_LIMIT
        and audit["centroid_limit"] == CENTROID_LIMIT
        and audit["shells"] == cad["shells"]
        and audit["boundary_euler"] == cad["boundary_euler"]
        and audit["boundary_triangles"] > 0
        and audit["status"] == status
        and math.isclose(audit["signed_volume_mm3"], mesh["volume_mm3"], rel_tol=1e-8)
        and math.isclose(audit["relative_volume_error"], delta, abs_tol=1e-8)
        and math.isclose(audit["centroid_error_diagonals"], center, abs_tol=1e-10)
    ):
        raise ValueError("inconsistent mesh audit")


def archive(run, output):
    manifest = loads((run / "manifest.json").read_text())
    if manifest.get("version") not in (2, 3):
        raise ValueError("requires a v2 or v3 run with worker-recorded mesh hashes")
    cases = [c for d in manifest["documents"] for c in variants(d)]
    rows = [loads(line) for line in (run / "rows.jsonl").read_text().splitlines()]
    if (
        not cases
        or cases != manifest["cases"]
        or len(cases) != len(rows)
        or len({c["id"] for c in cases}) != len(cases)
    ):
        raise ValueError("incomplete or altered manifest")
    files = {f: None for f in ("manifest.json", "rows.jsonl", "summary.json")}
    identity = batch_identity(cases)
    for case, row in zip(cases, rows, strict=True):
        if row.get("batch") != identity:
            raise ValueError("batch identity mismatch")
        if any(
            row[k] != case[k]
            for k in ("id", "family", "parent", "child", "contract", "kind", "target")
        ):
            raise ValueError("row does not match planned intervention")
        name = row["id"]
        check_evidence(case, row, manifest["mesh_size"], manifest["version"])
        actual_input = loads((run / name / "input.json").read_text())
        expected_input = {
            "case": {k: case[k] for k in ("steps", "spec", "values")},
            "mesh_size": manifest["mesh_size"],
        }
        if actual_input != expected_input:
            raise ValueError("worker input mismatch")
        if (row.get("error") or {}).get("stage") != "worker":
            observed = loads((run / name / "result.json").read_text())
            if observed != {
                k: v for k, v in row.items() if k not in case and k != "batch"
            }:
                raise ValueError("worker result mismatch")
        if row.get("step_sha256"):
            files[f"{name}/part.step"] = row["step_sha256"]
        if row.get("mesh"):
            files[f"{name}/part.msh"] = row["mesh_sha256"]
    if loads((run / "summary.json").read_text()) != summarize(rows):
        raise ValueError("summary does not match rows")
    hashes = {}
    with tempfile.NamedTemporaryFile(dir=output.parent) as tmp:
        with ZipFile(tmp, "w", compression=ZIP_DEFLATED) as bundle:
            for f, expected in files.items():
                data = (run / f).read_bytes()
                hashes[f] = sha256(data).hexdigest()
                if expected is not None and hashes[f] != expected:
                    raise ValueError(f"artifact hash mismatch in {f}")
                bundle.writestr(f, data)
            bundle.writestr(
                "sha256.json", json.dumps(hashes, indent=2, sort_keys=True) + "\n"
            )
        tmp.flush()
        link(tmp.name, output)
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(f"Packed {archive(args.run, args.output)} files plus SHA-256 manifest.")
