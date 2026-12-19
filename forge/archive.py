"""Verify a complete campaign and bundle its compact evidence, not worker logs."""

import argparse
import json
import math
import tempfile
from hashlib import sha256
from os import link
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import datum, taper
from .cases import batch_identity, variants
from .crosscheck import validate_comparison
from .inspect import geometry_checks, legacy_region_passes, verdict
from .invariants import qualify
from .local import validate_screen
from .mesh import CENTROID_LIMIT, VOLUME_LIMIT
from .overlap import LIMIT
from .policy import eligibility, experiment, selection
from .recheck import verify_artifacts
from .run import summarize
from .strict import key, loads


def _numeric(x):
    return type(x) in (int, float) and math.isfinite(x)


def _reconcile(case, row, version):
    spec = case["spec"]
    checks = row["checks"]
    structure, recomputed = geometry_checks(
        row["facts"], spec["bounds"], spec, row["before"]
    )
    if structure != row["structure"] or any(
        checks[k] != v for k, v in recomputed.items()
    ):
        raise ValueError("CAD measurements do not support verdict")
    previous = 0.0
    unchanged = []
    for step in row["trace"]:
        current = step["volume_mm3"]
        delta = current - previous
        changed = (delta if step["op"] == "add" else -delta) > 1e-8
        if not (
            _numeric(current)
            and current > 0
            and _numeric(step["delta_mm3"])
            and math.isclose(step["delta_mm3"], delta, abs_tol=1e-10, rel_tol=1e-12)
            and step["effective"] is changed
            and type(step["solids"]) is int
            and step["solids"] > 0
        ):
            raise ValueError("inconsistent operation trace")
        if not changed:
            unchanged.append(step["id"])
        previous = current
    if checks["effective_steps"] != {
        "ineffective": unchanged,
        "status": "fail" if unchanged else "pass",
    }:
        raise ValueError("inconsistent operation verdict")
    expected = {"region:" + r["id"]: r["expect"] for r in spec["regions"]}
    expected.update({"openings:" + k: v for k, v in spec.get("openings", {}).items()})
    for name, want in expected.items():
        result = checks[name]
        if result["status"] == "unverified":
            if not result.get("reason"):
                raise ValueError("unexplained unverified measurement")
            continue
        if structure != "pass" or result.get("expected") != want:
            raise ValueError("unexpected fixture result")
        if name.startswith("region:"):
            ratio = result.get("occupied_fraction")
            capacity = result.get("fixture_mm3")
            if not (
                _numeric(ratio)
                and -1e-6 <= ratio <= 1 + 1e-6
                and _numeric(capacity)
                and capacity > 1e-9
            ):
                raise ValueError("invalid region measurement")
            if version >= 6 or "violation_mm3" in result:
                residual = result["violation_mm3"]
                if (
                    not _numeric(residual)
                    or residual < 0
                    or not math.isclose(
                        ratio,
                        residual / capacity
                        if want == "void"
                        else 1 - residual / capacity,
                        rel_tol=0,
                        abs_tol=1e-14,
                    )
                ):
                    raise ValueError("invalid fixture residual")
                ok = residual == 0
            else:
                ok = legacy_region_passes(want, ratio)
        else:
            actual = result.get("actual")
            if type(actual) is not int or actual < 0:
                raise ValueError("invalid opening count")
            ok = actual == want
        if (result["status"] == "pass") != ok:
            raise ValueError("measurement contradicts fixture verdict")


def _stage_v4(row, size, research, version):
    outcome = row["mesh_outcome"]
    error = row.get("error")
    if row["experiment"] != experiment(size, research) or row[
        "eligibility"
    ] != eligibility(row, legacy=version < 6):
        raise ValueError("inconsistent experiment or eligibility")
    if outcome in ("worker_error", "unverified_cad") and error:
        if (
            error.get("stage")
            not in (("worker",) if outcome == "worker_error" else ("build", "validate"))
            or not error.get("reason")
            or row["status"] != "unverified"
            or row.get("checks")
            or row.get("mesh")
            or row.get("mesh_sha256")
        ):
            raise ValueError("unexpected evidence for incomplete CAD")
        return False
    chosen = selection(row, size, research)
    failures = {
        "interrupted": ("worker", "mesh"),
        "generation_error": ("mesh",),
        "export_error": ("mesh",),
        "audit_error": ("mesh_audit",),
    }
    if chosen != "attempt":
        if outcome != chosen or error:
            raise ValueError("inconsistent skip reason")
    elif outcome == "measured":
        if error:
            raise ValueError("unexpected error on measured mesh")
    elif (
        not error
        or error.get("stage") not in failures.get(outcome, ())
        or not error.get("reason")
    ):
        raise ValueError("inconsistent mesh outcome")
    return True


def check_evidence(case, row, mesh_size, version=3, research=False):
    """Reject incomplete or conflicting labels even if a summary was regenerated."""
    try:
        _check_evidence(case, row, mesh_size, version, research)
    except (
        TypeError,
        KeyError,
        AttributeError,
        ZeroDivisionError,
        OverflowError,
    ) as exc:
        raise ValueError(f"malformed measurement evidence: {exc}") from exc


def _check_evidence(case, row, mesh_size, version, research):
    error = row.get("error")
    if version >= 6:
        times = row.get("seconds", {})
        if (
            not isinstance(times, dict)
            or set(times) - {"build", "validate", "mesh", "mesh_audit"}
            or any(not _numeric(v) or v < 0 for v in times.values())
        ):
            raise ValueError("invalid stage durations")
        stages = ("build", "validate", "mesh", "mesh_audit")
        last = (error or {}).get("stage")
        if last == "worker":
            count = 2 if row["mesh_outcome"] == "interrupted" else 0
        elif last in stages:
            count = stages.index(last) + 1
        else:
            count = 4 if row["mesh_outcome"] == "measured" else 2
        if set(times) != set(stages[:count]):
            raise ValueError("inconsistent stage durations")
    if version >= 4:
        if not _stage_v4(row, mesh_size, research, version):
            return
    elif error:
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
    if "coaxial_taper" in spec:
        required.add("coaxial_taper")
        check = checks["coaxial_taper"]
        if check.get("status") == "unverified":
            if not check.get("reason") or set(check) != {"status", "reason"}:
                raise ValueError("invalid unverified taper")
        elif key(check) != key(
            taper.evaluate(spec["coaxial_taper"], check.get("actual"))
        ):
            raise ValueError("inconsistent taper observation")
    if "rectangular_pocket" in spec:
        required.add("rectangular_pocket")
        observation = checks["rectangular_pocket"]
        if observation["status"] == "unverified":
            if not observation.get("reason"):
                raise ValueError("missing pocket evidence")
        elif actual := observation.get("actual"):
            if key(observation) != key(
                datum.evaluate(spec["rectangular_pocket"], actual)
            ):
                raise ValueError("inconsistent pocket observation")
        else:
            raise ValueError("missing pocket measurement")
    if set(checks) != required or any(
        c.get("status") not in ("pass", "fail", "unverified") for c in checks.values()
    ):
        raise ValueError("missing or unknown validation checks")
    expected_status = verdict(checks)
    if version >= 5:
        validate_comparison(row["crosscheck"], case, row["facts"])
        if (
            expected_status == "pass" and row["crosscheck"]["status"] != "consistent"
        ) or (version >= 6 and row["crosscheck"]["status"] == "disagreement"):
            expected_status = "unverified"
    if (
        expected_status != row["status"]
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
    if version >= 3:
        _reconcile(case, row, version)
    expected_mesh = mesh_size is not None and row["status"] == "pass" and not error
    if version >= 4:
        expected_mesh = row["mesh_outcome"] in ("measured", "audit_error")
    if expected_mesh != bool(row.get("mesh")) or expected_mesh != bool(
        row.get("mesh_sha256")
    ):
        raise ValueError("missing or unexpected mesh evidence")
    if expected_mesh:
        m = row["mesh"]
        if not (
            type(m["nodes"]) is int
            and m["nodes"] > 0
            and type(m["elements"]) is int
            and m["elements"] > 0
            and all(_numeric(m[k]) for k in ("volume_mm3", "min_sicn", "p01_sicn"))
            and m["volume_mm3"] > 0
            and 0 < m["min_sicn"] <= m["p01_sicn"] <= 1.000001
        ):
            raise ValueError("invalid mesh evidence")
        if version >= 4 and row["mesh_outcome"] == "audit_error":
            if "audit" in m:
                raise ValueError("unexpected audit on failed mesh check")
            return
        if version >= 3:
            check_mesh_audit(m, row["facts"])
        if version >= 4:
            validate_screen(m["audit"].get("local", {}), case, m)
        if version >= 6 and m["audit"].get("containment", {}).get("status") not in (
            "pass",
            "review",
            "unverified",
        ):
            raise ValueError("missing reverse containment evidence")
        if "rectangular_pocket" in spec:
            coverage = m["audit"]["containment"]["rectangular_pocket"]
            if observation["status"] == "unverified":
                if coverage != {"status": "unverified"}:
                    raise ValueError("invented pocket coverage")
            else:
                verified = datum.patch_verdict(
                    coverage["patches"], observation["actual"], spec["bounds"][5]
                )
                if key(verified) != key(coverage):
                    raise ValueError("inconsistent pocket coverage")
        if version >= 5:
            check = m["audit"]["overlap"]
            if (
                check["method"] != "tet-sat-v1"
                or type(check["pairs"]) is not int
                or not 0
                <= check["pairs"]
                <= min(LIMIT, m["elements"] * (m["elements"] - 1) // 2)
                or not _numeric(check["tolerance_mm"])
                or check["tolerance_mm"] <= 0
            ):
                raise ValueError("invalid overlap evidence")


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
    if type(manifest.get("version")) is not int or manifest["version"] != 6:
        raise ValueError("only current schema 6 runs may be newly published")
    research = manifest.get("research")
    size = manifest.get("mesh_size")
    if size is not None and (type(size) not in (int, float) or not 0.1 <= size <= 100):
        raise ValueError("invalid campaign mesh size")
    if type(research) is not bool or (research and manifest["mesh_size"] is None):
        raise ValueError("invalid research mode")
    cases = [c for d in manifest["documents"] for c in variants(d)]
    rows = [loads(line) for line in (run / "rows.jsonl").read_text().splitlines()]
    if (
        not cases
        or key(cases) != key(manifest["cases"])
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
        actual_input = loads((run / name / "input.json").read_text())
        expected_input = {
            "case": {k: case[k] for k in ("steps", "spec", "values")},
            "mesh_size": manifest["mesh_size"],
        }
        if manifest["version"] >= 4:
            expected_input["research"] = research
        if key(actual_input) != key(expected_input):
            raise ValueError("worker input mismatch")
        check_evidence(case, row, manifest["mesh_size"], manifest["version"], research)
        if (
            row.get("mesh_outcome") == "interrupted"
            and row["error"]["stage"] == "worker"
        ):
            checkpoint = loads((run / name / "cad.json").read_text())
            if checkpoint != {
                k: v
                for k, v in row.items()
                if k not in case and k not in ("batch", "error", "eligibility")
            }:
                raise ValueError("worker checkpoint mismatch")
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
    for doc in manifest["documents"]:
        qualify(doc)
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
        # Validate the actual immutable candidate bytes before publication,
        # not a second read of potentially changing worker directories.
        with ZipFile(tmp.name) as bundle:
            if (
                key(loads(bundle.read("manifest.json"))) != key(manifest)
                or key(list(map(loads, bundle.read("rows.jsonl").splitlines())))
                != key(rows)
                or key(loads(bundle.read("summary.json"))) != key(summarize(rows))
            ):
                raise ValueError("campaign changed while archiving")
            verify_artifacts(cases, rows, bundle.read)
        link(tmp.name, output)
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(f"Packed {archive(args.run, args.output)} files plus SHA-256 manifest.")
