"""Export aligned pre-edit, post-edit and split ledgers from verified Forge archives."""

import argparse
import json
import math
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from designs import key

from . import datum
from .diagnostics import verified_snapshot
from .inspect import requirements
from .isolation import ENV, kernel
from .local import EPS_MM
from .mesh import CENTROID_LIMIT, VOLUME_LIMIT
from .replication import PUBLISHED, matched_decision, published_panels
from .run import write
from .strict import loads


def operation(step):
    return {"op": step["op"], "shape": step["shape"]}


def pre_edit(parent, case, graph, setup, contract, *, version=6):
    """Only the original graph, public constraints, proposed edit and mesher settings."""
    if parent["parent"] != case["parent"] or parent["child"] != case["parent"]:
        raise ValueError("not the nominal parent")
    old = parent["steps"]
    new = {s["id"]: s for s in case["steps"]}
    if [s["id"] for s in old if s["id"] in new] != [s["id"] for s in case["steps"]]:
        raise ValueError("unsupported reordering or insertion")
    edits = []
    for i, s in enumerate(old):
        replacement = new.get(s["id"])
        if replacement != s:
            edits.append(
                {"index": i, "replace": operation(replacement) if replacement else None}
            )
    # Frozen schema 5 omitted parameter fixtures. Schema 6 encodes all public
    # predeclared requirements, including the proposed parameter setting and
    # CAD vs mesh scope. Never include private names, targets or observations.
    bounds, probes = requirements(
        {k: v for k, v in contract.items() if k != "parameter_regions"},
        parent["values"],
    )
    result = {
        "graph": graph,
        "program": [operation(s) for s in old],
        "edits": edits,
        "constraints": {
            "bounds": bounds,
            "regions": list(probes.values()),
            "openings": contract.get("openings", {}),
            "topology": contract.get("topology"),
        },
        "mesher": {
            k: setup[k] for k in ("size_mm", "order", "threads", "algorithm3d", "seed")
        },
    }
    if version >= 6:
        bounds, resolved = requirements(case["spec"], case["values"])
        exact = set(case["spec"].get("cad_only", []))
        if "coaxial_taper" in case["spec"]:
            result["constraints"]["coaxial_taper"] = {
                **case["spec"]["coaxial_taper"],
                "contact_mm": datum.DISTANCE_MM,
            }
        if "rectangular_pocket" in case["spec"]:
            result["constraints"]["rectangular_pocket"] = {
                **case["spec"]["rectangular_pocket"],
                "contact_mm": datum.DISTANCE_MM,
                "contact_deg": datum.ANGLE_DEG,
                "patch_area_relative": datum.AREA_REL,
            }
        result["constraints"].update(
            bounds=bounds,
            regions=list(resolved.values()),
            mesh_required=[name not in exact for name in resolved],
            units="mm",
            policy="residual-solid-and-containment-v1",
            tolerances={
                "allowed_residual_mm3": 0,
                "mesh_contact_mm": EPS_MM,
                "relative_volume_limit": VOLUME_LIMIT,
                "centroid_limit_diagonals": CENTROID_LIMIT,
            },
        )
    return result


def extract(blob):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.step"
        path.write_bytes(blob)
        out = path.with_suffix(".json")
        subprocess.run(
            kernel(path.parent, "graph", "/work/input.step", "/work/input.json"),
            env=ENV,
            stdin=subprocess.DEVNULL,
            timeout=30,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        return loads(out.read_text())


def measurements(row, case):
    """Physical gauge observations aligned to the anonymous public region list."""
    audit = (row.get("mesh") or {}).get("audit", {})
    local = audit.get("local", {}).get("regions", {})
    reverse = audit.get("containment", {}).get("regions", {})
    gauges = []
    for region in case["spec"]["regions"]:
        name = region["id"]
        cad = row.get("checks", {}).get("region:" + name, {})
        sample = local.get(name, {})
        coverage = reverse.get(name, {})
        gauges.append(
            {
                "fixture_mm3": cad.get("fixture_mm3"),
                "violation_mm3": cad.get("violation_mm3"),
                "sample_depth_mm": sample.get("depth_mm"),
                "minimum_radius_mm": sample.get("minimum_radius_mm"),
                "radial_intrusion_mm": sample.get("radial_intrusion_mm"),
                "seed_mm": coverage.get("seed_mm"),
                "in_mesh": coverage.get("in_mesh"),
                "boundary_triangle": coverage.get("boundary_triangle"),
            }
        )
    return {
        "regions": gauges,
        **(
            {"coaxial_taper": row.get("checks", {}).get("coaxial_taper")}
            if "coaxial_taper" in case["spec"]
            else {}
        ),
        **(
            {
                "rectangular_pocket": row.get("checks", {})
                .get("rectangular_pocket", {})
                .get("actual"),
                "pocket_patches": audit.get("containment", {})
                .get("rectangular_pocket", {})
                .get("patches"),
            }
            if "rectangular_pocket" in case["spec"]
            else {}
        ),
        "relative_volume_error": audit.get("relative_volume_error"),
        "centroid_error_diagonals": audit.get("centroid_error_diagonals"),
    }


def labels(row, child, *, case=None):
    mesh = row.get("mesh") or {}
    audit = mesh.get("audit") or {}
    local = audit.get("local") or {}
    result = {
        "graph": child,
        "cad": row["status"],
        "outcome": row["mesh_outcome"],
        "global": audit.get("status"),
        "local": local.get("status"),
        "depth_mm": local.get("max_depth_mm"),
        "elements": mesh.get("elements"),
        "min_sicn": mesh.get("min_sicn"),
        "mesh_seconds": row.get("seconds", {}).get("mesh"),
    }
    if case is not None:
        result["containment"] = audit["containment"]["status"] if audit else None
        result["eligibility"] = row["eligibility"]
        result["measurements"] = measurements(row, case)
    elif "containment" in audit:
        raise ValueError("current evidence requires a case for gauge alignment")
    return result


def export(paths, root, workers=3):
    if not 1 <= workers <= 12 or not paths:
        raise ValueError("expected archives and 1..12 workers")
    jobs = []
    blobs = {}

    # STEP headers can differ by timestamp. Key the graph by actual exchange
    # payload rather than trusting that equal recipe IDs imply equal B-reps.
    def payload_id(blob):
        _, marker, body = blob.partition(b"\nDATA;")
        return sha256(body if marker else blob).hexdigest()

    family_payload = {}
    child_payload = {}
    settings = set()
    seen = set()
    owners = {}
    family_contract = {}
    for path in paths:
        with verified_snapshot(path) as (z, rows):
            manifest = loads(z.read("manifest.json"))
            settings.add((manifest["version"], manifest["research"]))
            if len(settings) > 1:
                raise ValueError("cannot mix selection policies or schema versions")
            parents = {
                c["parent"]: c for c in manifest["cases"] if c["kind"] == "nominal"
            }
            specs = {d["family"]: d["spec"] for d in manifest["documents"]}
            for row, case in zip(rows, manifest["cases"], strict=True):
                parent = parents[case["parent"]]
                family = case["family"]
                lineage = (case["parent"], case["contract"])
                if family_contract.setdefault(family, lineage) != lineage:
                    raise ValueError(
                        "one fixed parent and contract required per family"
                    )
                pair = (case["child"], row["experiment"]["size_mm"])
                if pair in seen:
                    raise ValueError("duplicate child and resolution")
                seen.add(pair)
                program = key([operation(s) for s in case["steps"]])
                if owners.setdefault(program, family) != family:
                    raise ValueError("identical program crosses a family split")
                if row.get("step_sha256"):
                    blob = z.read(case["id"] + "/part.step")
                    if sha256(blob).hexdigest() != row["step_sha256"]:
                        raise ValueError("unmatched STEP")
                    digest = payload_id(blob)
                    if child_payload.setdefault(case["child"], digest) != digest:
                        raise ValueError("inconsistent STEP payload across runs")
                    if family_payload.setdefault(digest, family) != family:
                        raise ValueError(
                            "identical STEP payload crosses a family split"
                        )
                    blobs.setdefault(case["child"], blob)
                jobs.append((parent, case, row, specs[family]))
    if len(family_contract) < 2:
        raise ValueError("cannot make a family holdout")
    with ThreadPoolExecutor(workers) as pool:
        graphs = dict(zip(blobs, pool.map(extract, blobs.values()), strict=True))
    x, y, groups = [], [], []
    version = next(iter(settings))[0]
    panels = published_panels() if version >= 6 else None
    public_inputs = set()
    for parent, case, row, spec in jobs:
        graph = graphs.get(parent["child"])
        if not graph:
            raise ValueError("missing parent geometry")
        child = graphs[case["child"]] if row.get("step_sha256") else None
        if (
            child
            and row.get("facts")
            and not math.isclose(
                child["volume_mm3"], row["facts"]["volume_mm3"], rel_tol=1e-7
            )
        ):
            raise ValueError("inconsistent child across resolutions")
        public = pre_edit(parent, case, graph, row["experiment"], spec, version=version)
        if version >= 6:
            fingerprint = key(public)
            if fingerprint in public_inputs:
                raise ValueError(
                    "duplicate public input; separate stochastic replicates"
                )
            public_inputs.add(fingerprint)
        x.append(public)
        outcome = labels(row, child, case=case if version >= 6 else None)
        if panels is not None:
            outcome["replication"] = matched_decision(panels, case, row)
        y.append(outcome)
        groups.append(
            {
                "family": case["family"],
                "parent": case["parent"],
                "child": case["child"],
                "case": case["id"],
                "contract": case["contract"],
                "step_sha256": row.get("step_sha256"),
            }
        )
    root.mkdir(parents=True, exist_ok=False)
    digests = {}
    for name, records in [("inputs", x), ("outcomes", y), ("lineage", groups)]:
        body = "".join(
            json.dumps(r, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
            for r in records
        ).encode()
        (root / (name + ".jsonl")).write_bytes(body)
        digests[name] = sha256(body).hexdigest()
    folds = {
        family: [i for i, g in enumerate(groups) if g["family"] == family]
        for family in sorted(family_contract)
    }
    summary = {
        "rows": len(x),
        "graphs": len(graphs),
        "holdout_indices": folds,
        "sha256": digests,
    }
    if version >= 6:
        summary["archive_schema"] = version
        summary["replication_sha256"] = PUBLISHED
    write(root / "manifest.json", summary)
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("archives", type=Path, nargs="+")
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    print(export(args.archives, args.output, args.workers)["rows"], "transitions")
