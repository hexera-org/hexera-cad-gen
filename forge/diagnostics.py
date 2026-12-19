"""Audit matched campaigns for selective observation, trivial labels and resolution drift."""

import argparse
import json
from collections import Counter, defaultdict
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .archive import check_evidence
from .cases import batch_identity, variants
from .invariants import qualify
from .recheck import verify_artifacts
from .run import summarize
from .strict import key as fingerprint
from .strict import loads

# Historical algorithms cannot verify new evidence. Keep only the exact
# published archives available for regression and historical comparison.
FROZEN = {
    "367bb1cd174eb982e1ac3bd4be746c3429c219ec95358c877af7c76fff9e8e69",
    "2bc0724caf1c335aec6798e926d71a52dbf60dfaf69d7a056d01ebc6e2afb402",
    "8ec75a2af48b4b772241c350cccc4f697cc89c03b6d8dd89ac5200aca0d1957c",
    "1f0bb118435b979dce92961fa167f63db3db9c37186a8f3f9113825b1b3e2c75",
    "b16439b3cb087e40289bb953b1ead72153f4beaa8386f3cf5832afa586ea19f1",
    "be2f1a703ea09d359152465628395ae579d024c4da95e59859b5ce509aab88f2",
    "4feba74346a6ffce184726f8736fd09eb7fbbaae836149c279b78368fd8f796e",
    "90d3f3a5f8f0abae580337b5a6b1782be4fb075a7b7f8d9cedfbcae98ae5a1ba",
    "f2bd22293f210a404db7a1cccef0302cb6e82ad4dc8739d16ff5af1ddd3ef973",
}


MAX_BUNDLE = 128 * 1024 * 1024
MAX_MEMBER = 64 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024


@contextmanager
def verified_snapshot(root):
    """Read, verify and consume the same bounded ZIP, even if the path changes."""
    with root.open("rb") as stream:
        raw = stream.read(MAX_BUNDLE + 1)
    if len(raw) > MAX_BUNDLE:
        raise ValueError("archive exceeds input budget")
    with ZipFile(BytesIO(raw)) as z:
        members = z.infolist()
        if (
            len(members) > 4096
            or sum(i.file_size for i in members) > MAX_TOTAL
            or any(
                i.file_size > MAX_MEMBER
                or i.compress_type not in (ZIP_DEFLATED, ZIP_STORED)
                or i.flag_bits & 1
                for i in members
            )
        ):
            raise ValueError(
                "archive exceeds expansion budget or uses unsupported encoding"
            )
        if len(set(z.namelist())) != len(members):
            raise ValueError("duplicate archive member")
        digests = loads(z.read("sha256.json"))
        if len(z.namelist()) != len(digests) + 1 or set(z.namelist()) != set(
            digests
        ) | {"sha256.json"}:
            raise ValueError("archive inventory mismatch")
        for name, expected in digests.items():
            with z.open(name) as f:
                digest = sha256()
                for chunk in iter(lambda: f.read(1048576), b""):
                    digest.update(chunk)
            if digest.hexdigest() != expected:
                raise ValueError(f"archive hash mismatch: {name}")
        legacy = loads(z.read("manifest.json")).get("version") in (4, 5)
        if legacy and sha256(raw).hexdigest() not in FROZEN:
            raise ValueError("unrecognized legacy archive; regenerate under schema 6")
        rows = _read_evidence(z.read, legacy=legacy)
        expected_files = {"manifest.json", "rows.jsonl", "summary.json"}
        for r in rows:
            for field, filename in [
                ("step_sha256", "part.step"),
                ("mesh_sha256", "part.msh"),
            ]:
                if r.get(field):
                    name = r["id"] + "/" + filename
                    expected_files.add(name)
                    if digests.get(name) != r[field]:
                        raise ValueError("artifact does not match measurement")
        if set(digests) != expected_files:
            raise ValueError("unexpected artifact inventory")
        yield z, rows


def read_run(root):
    if root.is_file():
        with verified_snapshot(root) as (_, rows):
            return rows
    return _read_evidence(lambda name: (root / name).read_bytes())


def _read_evidence(read, *, legacy=False):
    manifest = loads(read("manifest.json"))
    if (
        type(manifest["version"]) is not int
        or (not legacy and manifest["version"] != 6)
        or type(manifest.get("research")) is not bool
        or type(manifest["mesh_size"]) not in (int, float)
        or not 0.1 <= manifest["mesh_size"] <= 100
    ):
        raise ValueError("expected a frozen archive or current mesh campaign")
    cases = [c for d in manifest["documents"] for c in variants(d)]
    rows = [loads(line) for line in read("rows.jsonl").splitlines()]
    if (
        not rows
        or fingerprint(cases) != fingerprint(manifest["cases"])
        or len({c["id"] for c in cases}) != len(cases)
        or len(rows) != len(cases)
    ):
        raise ValueError("incomplete or inconsistent plan")
    population = batch_identity(cases)
    for row, case in zip(rows, cases, strict=True):
        if row["batch"] != population or any(
            row[k] != case[k]
            for k in ("family", "id", "parent", "child", "target", "contract", "kind")
        ):
            raise ValueError("unplanned observation")
        check_evidence(
            case, row, manifest["mesh_size"], manifest["version"], manifest["research"]
        )
    if summarize(rows) != loads(read("summary.json")):
        raise ValueError("inconsistent campaign summary")
    if not legacy:
        for doc in manifest["documents"]:
            qualify(doc)
        verify_artifacts(cases, rows, read)
    return rows


def shortcuts(records):
    """Descriptive partition purity is an optimistic leakage diagnostic, not accuracy."""

    def purity(keys):
        bins = defaultdict(Counter)
        for r in records:
            bins[tuple(r[k] for k in keys)][r["label"]] += 1
        return {
            "bins": len(bins),
            "correct_in_sample": sum(max(c.values()) for c in bins.values()),
            "singleton_bins": sum(sum(c.values()) == 1 for c in bins.values()),
        }

    labels = Counter(r["label"] for r in records)
    output = {
        "n": len(records),
        "counts": dict(labels),
        "constant_or_empty": len(labels) < 2,
        "majority": purity([]),
        "family_only": purity(["family"]),
        "size_only": purity(["size"]),
        "family_and_size": purity(["family", "size"]),
        "kind_only": purity(["kind"]),
        "target_present": purity(["has_target"]),
    }
    # Cross-family comparator. Never use a held-out outcome or break ties in its favor.
    folds = {}
    for family in sorted({r["family"] for r in records}):
        training = [r for r in records if r["family"] != family]
        if not training:
            continue
        test = [r for r in records if r["family"] == family]
        by_size = defaultdict(Counter)
        all_counts = Counter()
        for r in training:
            by_size[r["size"]][r["label"]] += 1
            all_counts[r["label"]] += 1

        def predict(size, by_size=by_size, all_counts=all_counts):
            c = by_size.get(size, all_counts)
            return min(c, key=lambda v: (-c[v], v))

        folds[family] = {
            "n": len(test),
            "correct": sum(predict(r["size"]) == r["label"] for r in test),
        }
    output["size_leave_family_out"] = folds
    return output


def analyze(runs):
    if len(runs) < 2 or any(not run for run in runs):
        raise ValueError("need two or more matched runs")
    sizes = [run[0]["experiment"]["size_mm"] for run in runs]
    if len(set(sizes)) != len(sizes):
        raise ValueError("duplicate resolution")
    rows = [r for run in runs for r in run]
    if (
        len({r["batch"] for r in rows}) != 1
        or len({r["experiment"]["selection"] for r in rows}) != 1
    ):
        raise ValueError("cannot pool unmatched populations or policies")
    versions = {r["gmsh"] for r in rows if "gmsh" in r}
    if len(versions) > 1:
        raise ValueError("different mesher versions")
    targets = defaultdict(list)
    coverage = []
    groups = defaultdict(list)
    for run in runs:
        if (
            len({r["experiment"]["size_mm"] for r in run}) != 1
            or batch_identity(run) != rows[0]["batch"]
        ):
            raise ValueError("mixed or incomplete run")
        approved = [r for r in run if r["status"] == "pass"]
        rejected = [r for r in run if r["status"] == "fail"]
        coverage.append(
            {
                "size_mm": run[0]["experiment"]["size_mm"],
                "by_cad": {
                    s: dict(Counter(r["mesh_outcome"] for r in run if r["status"] == s))
                    for s in ("pass", "fail", "unverified")
                },
                "rejected_but_meshed": sum(bool(r.get("mesh")) for r in rejected),
                "approved_with_local_witness": sum(
                    r["mesh_outcome"] == "measured"
                    and r["mesh"]["audit"]["local"]["status"] == "review"
                    for r in approved
                ),
            }
        )
        for r in run:
            meta = {
                "family": r["family"],
                "kind": r["kind"],
                "has_target": r["target"] is not None,
                "size": r["experiment"]["size_mm"],
            }
            if r["status"] != "unverified":
                targets["cad"].append({**meta, "label": r["status"]})
            groups[r["child"]].append(r)
            if r["mesh_outcome"] != "measured" or r["status"] != "pass":
                continue
            audit = r["mesh"]["audit"]
            targets["approved_global"].append({**meta, "label": audit["status"]})
            targets["approved_local"].append(
                {**meta, "label": audit["local"]["status"]}
            )

    trends = []
    for child, group in sorted(groups.items()):
        ordered = sorted(group, key=lambda r: r["experiment"]["size_mm"], reverse=True)
        values = [
            r["mesh"]["audit"]["local"]["max_depth_mm"]
            if r["mesh_outcome"] == "measured"
            else None
            for r in ordered
        ]
        trends.append(
            {
                "child": child,
                "case": ordered[0]["id"],
                "depth_mm": values,
                "range_mm": None if None in values else max(values) - min(values),
            }
        )
    return {
        "batch": rows[0]["batch"],
        "selection": rows[0]["experiment"]["selection"],
        "gmsh": sorted(versions),
        "parents": len({r["parent"] for r in rows}),
        "attempts": len(rows),
        "coverage": sorted(coverage, key=lambda c: c["size_mm"], reverse=True),
        "shortcuts": {
            k: shortcuts(targets[k])
            for k in ("cad", "approved_global", "approved_local")
        },
        "sizes_coarse_to_fine_mm": sorted(sizes, reverse=True),
        "witness_sensitivity": trends,
        "trainability_warnings": warnings_for(targets),
    }


def warnings_for(targets):
    warnings = []
    for name, records in targets.items():
        report = shortcuts(records)
        if report["constant_or_empty"]:
            warnings.append(f"{name}: no label contrast")
            continue
        for key in (
            "kind_only",
            "target_present",
            "family_only",
            "size_only",
            "family_and_size",
        ):
            shortcut = report[key]
            if (
                shortcut["correct_in_sample"] == len(records)
                and not shortcut["singleton_bins"]
            ):
                warnings.append(f"{name}: perfect in-sample shortcut via {key}")
    return warnings


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    report = analyze([read_run(r) for r in parser.parse_args().runs])
    print(json.dumps(report, allow_nan=False, indent=2, sort_keys=True))
