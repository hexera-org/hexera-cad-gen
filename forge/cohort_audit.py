"""Post-hoc coverage, missing-evidence and endpoint checks. No model training."""

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from . import datum
from .ranking import target, vector
from .replication import PUBLISHED, decision, published_panels
from .run import write
from .strict import key, loads
from .topology import signature


def audit(root):
    manifest = loads((root / "manifest.json").read_bytes())
    if (
        manifest.get("archive_schema") != 6
        or manifest.get("replication_sha256") != PUBLISHED
    ):
        raise ValueError("expected current evidence and pinned replication panel")
    tables = []
    for name in ("inputs", "outcomes", "lineage"):
        body = (root / (name + ".jsonl")).read_bytes()
        if sha256(body).hexdigest() != manifest["sha256"][name]:
            raise ValueError("changed transition ledger")
        tables.append(list(map(loads, body.splitlines())))
    panels = published_panels()
    if manifest["rows"] != len(panels) or any(len(t) != len(panels) for t in tables):
        raise ValueError("incomplete cohort")
    raw = set()
    old = set()
    new = set()
    together = set()
    children = set()
    parents = set()
    replicated = set()
    per_family = Counter()
    statuses = Counter()
    ignored = 0
    blocked = 0
    shortcuts = Counter()
    for x, y, lineage in zip(*tables, strict=True):
        child = lineage["child"]
        family = lineage["family"]
        panel = panels.pop((child, lineage["contract"], x["mesher"]["size_mm"]), None)
        if (
            not panel
            or panel["parent"] != lineage["parent"]
            or panel["case"] != lineage["case"]
            or not panel["case"].startswith(family + "-")
            or decision(panel["trials"]) != y["replication"]
        ):
            raise ValueError("unmatched panel")
        baseline = panel["trials"][0]
        if any(
            y[k] != baseline[b]
            for k, b in [
                ("cad", "cad"),
                ("outcome", "stage"),
                ("eligibility", "eligibility"),
                ("local", "local"),
                ("global", "global"),
                ("containment", "containment"),
                ("elements", "elements"),
            ]
        ):
            raise ValueError("outcome differs from pinned observation")
        regions = x["constraints"]["regions"]
        requirement = x["constraints"].get("rectangular_pocket")
        if (requirement is None) != (baseline["pocket"] is None):
            raise ValueError("missing or invented pocket requirement")
        if requirement is not None:
            pocket = y["measurements"].get("rectangular_pocket")
            if key(pocket) != key(baseline["pocket"].get("actual")) or key(
                y["measurements"].get("pocket_patches")
            ) != key((baseline["patches"] or {}).get("patches")):
                raise ValueError("changed pocket observation")
            if (
                not pocket
                or requirement["contact_mm"] != datum.DISTANCE_MM
                or requirement["contact_deg"] != datum.ANGLE_DEG
                or requirement["patch_area_relative"] != datum.AREA_REL
                or (
                    y["cad"] == "pass"
                    and datum.evaluate(requirement, pocket)["status"] != "pass"
                )
            ):
                raise ValueError("missing or inconsistent pocket measurement")
            if y["outcome"] == "measured":
                coverage = datum.patch_verdict(
                    y["measurements"].get("pocket_patches"),
                    pocket,
                    x["constraints"]["bounds"][5],
                )
                if y["containment"] == "pass" and coverage["status"] != "pass":
                    raise ValueError("inconsistent pocket coverage")
        if (
            not len(regions)
            == len(x["constraints"]["mesh_required"])
            == len(y["measurements"]["regions"])
        ):
            raise ValueError("misaligned measurements")
        statuses[y["replication"]] += 1
        children.add(child)
        parents.add(lineage["parent"])
        shortcuts[family, len(regions), y["cad"]] += 1
        try:
            success = target(y)[0]
        except ValueError:
            if y["replication"] not in (
                "unverified",
                "placement_or_seed_sensitive",
                "cad_unverified",
            ):
                raise
        else:
            if y["replication"] not in ("review", "cad_rejected", "replicated_screen"):
                raise ValueError("unsupported result was scored")
            if success:
                replicated.add(child)
                per_family[family] += 1
        try:
            target({k: v for k, v in y.items() if k != "measurements"})
        except ValueError:
            blocked += 1
        else:
            raise ValueError("measurement removal bypassed grading")
        raw.add(key(x))
        a = tuple(vector(x, "dsl_both"))
        b = signature(x)
        old.add(a)
        new.add(b)
        together.add(a + b)
        damaged = deepcopy(x)
        for layer in ("incidence", "proximity"):
            for edge in damaged["graph"][layer]:
                edge["faces"] = [0, 0]
        ignored += int(tuple(vector(damaged, "dsl_both")) == a)
        try:
            signature(damaged)
        except ValueError:
            continue
        raise ValueError("endpoint removal undetected")
    if panels or len(raw) != manifest["rows"] or len(children) != manifest["graphs"]:
        raise ValueError("missing panel or repeated input")
    bins = {(family, n) for family, n, _ in shortcuts}
    return {
        "development_only": True,
        "paid_enabled": False,
        "public_inputs": len(raw),
        "parents": len(parents),
        "children": len(children),
        "non_nominal_follow_on_parents": len(
            {g["child"] for g in tables[2] if g["parent"] != g["child"]} & parents
        ),
        "replication": dict(statuses),
        "distinct_replicated_children": len(replicated),
        "replicated_by_family": dict(per_family),
        "missing_measurements_rejected": blocked,
        "legacy_endpoint_ablation_unchanged": ignored,
        "invalid_endpoint_ablation_rejected": len(raw),
        "distinct_legacy_vectors": len(old),
        "distinct_endpoint_vectors": len(new),
        "distinct_concatenated_vectors": len(together),
        "family_and_region_count_in_sample_cad_majority_correct": sum(
            max(shortcuts[f, n, s] for s in ("pass", "fail")) for f, n in bins
        ),
        "input_sha256": manifest["sha256"]["inputs"],
        "panel_sha256": PUBLISHED,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write(args.output, audit(args.export))
