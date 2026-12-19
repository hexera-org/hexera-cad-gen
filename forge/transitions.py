"""Export aligned pre-edit, post-edit and split ledgers from verified Forge archives."""

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from designs import key

from .diagnostics import read_run
from .inspect import requirements
from .run import write
from .strict import loads


def operation(step):
    return {"op": step["op"], "shape": step["shape"]}


def pre_edit(parent, case, graph, setup, contract):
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
    # Only invariant functional regions; never use the child-specific probe set,
    # probe names, action names, sampling policy, source or expected fault labels.
    bounds, probes = requirements(
        {k: v for k, v in contract.items() if k != "parameter_regions"},
        parent["values"],
    )
    return {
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


def extract(blob):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.step"
        path.write_bytes(blob)
        out = path.with_suffix(".json")
        subprocess.run(
            [sys.executable, "-m", "forge.graph", str(path), str(out)],
            env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
            cwd=Path(__file__).resolve().parents[1],
            timeout=30,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        return loads(out.read_text())


def labels(row, child):
    mesh = row.get("mesh") or {}
    audit = mesh.get("audit") or {}
    local = audit.get("local") or {}
    return {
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
        rows = read_run(path)
        with ZipFile(path) as z:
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
        x.append(pre_edit(parent, case, graph, row["experiment"], spec))
        y.append(labels(row, child))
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
    write(root / "manifest.json", summary)
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("archives", type=Path, nargs="+")
    p.add_argument("--workers", type=int, default=3)
    args = p.parse_args()
    print(export(args.archives, args.output, args.workers)["rows"], "transitions")
