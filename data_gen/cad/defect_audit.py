"""Blind single-file screening; only the offline scorer sees external answers."""

import hashlib
import json
import math
from collections import Counter

from ..strict import loads
from .viewport import inspect


def match(points, regions):
    """Maximum one-to-one point to ROI matching, including overlapping regions."""
    owner = {}

    def visit(i, seen):
        roi = regions[i]
        for j, point in enumerate(points):
            if j in seen or not all(
                abs(p - c) <= h
                for p, c, h in zip(point, roi["center"], roi["half_size"], strict=True)
            ):
                continue
            seen.add(j)
            if j not in owner or visit(owner[j], seen):
                owner[j] = i
                return True
        return False

    for i in range(len(regions)):
        visit(i, set())
    return sorted(owner.values())


def _file(root, name):
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("invalid fixture path")
    return path


def new_points(candidate, reference):
    """Secondary paired metric only. Both models must use the same frame."""
    return [
        f["point_mm"]
        for f in candidate
        if not any(
            f["kind"] == g["kind"] and math.dist(f["point_mm"], g["point_mm"]) < 1e-5
            for g in reference
        )
    ]


def run(manifest, out, *, extended=False):
    root = manifest.resolve(strict=True).parents[2]
    if out.resolve().is_relative_to(root):
        raise ValueError("keep audit outside dataset")
    raw = manifest.read_bytes()
    cases = loads(raw)["cases"]
    if not 1 <= len(cases) <= 500 or len({c["case_id"] for c in cases}) != len(cases):
        raise ValueError("invalid campaign")
    controls = {c["reference_sha256"] for c in cases}
    samples = {c["sample_sha256"] for c in cases}
    if len(samples) != len(cases) or samples & controls:
        raise ValueError("duplicate or overlapping samples")
    inputs = {}
    for c in cases:
        for digest, name in [
            (c["sample_sha256"], c["sample_path"]),
            (c["reference_sha256"], f"answers/references/{c['reference_sha256']}.step"),
        ]:
            path = _file(root, name)
            if digest in inputs and inputs[digest] != path:
                raise ValueError("ambiguous file identity")
            inputs[digest] = path
    out.mkdir(mode=0o700)
    predictions = {}
    unverified = 0
    truncated = 0
    budgets = (1, 3, 5, 8)
    workload = Counter()
    localized = Counter()
    with (out / "predictions.jsonl").open("x") as stream:
        for digest, path in sorted(inputs.items()):
            report, _ = inspect(
                path, expected=digest, **({"extended": True} if extended else {})
            )
            predictions[digest] = report["findings"]
            if extended:
                extra = report["extended"]
                predictions[digest] = extra["review"]
                unverified += int(
                    extra["inner_shell_count"] is None
                    or extra["wall_screen"]["status"] == "unverified"
                )
                truncated += int(
                    extra["shells_truncated"]
                    or bool(extra["remaining_small_hits"])
                    or bool(extra["nearby"])
                )
            print(json.dumps(report, allow_nan=False), file=stream, flush=True)
    # All predictions closed before reading any answer records.
    totals = Counter()
    hits = Counter()
    rows = []
    for c in cases:
        data = _file(root, c["answer_path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != c["answer_sha256"]:
            raise ValueError("answer digest mismatch")
        answer = loads(data)
        labels = answer["defects"]
        if (
            answer["case_id"] != c["case_id"]
            or answer["candidate_sha256"] != c["sample_sha256"]
            or answer["reference_sha256"] != c["reference_sha256"]
            or not 1 <= len(labels) == c["defect_count"] <= 12
        ):
            raise ValueError("mismatched answer")
        regions = [d["region_of_interest_mm"] for d in labels]
        for region in regions:
            for field in ("center", "half_size"):
                v = region[field]
                if len(v) != 3 or not all(
                    type(x) in (float, int)
                    and math.isfinite(x)
                    and (field == "center" or x > 0)
                    for x in v
                ):
                    raise ValueError("invalid region")
        candidate = predictions[c["sample_sha256"]]
        reference = predictions[c["reference_sha256"]]
        points = [f["point_mm"] for f in candidate]
        paired = new_points(candidate, reference)
        matched = match(points, regions)
        if extended:
            for budget in budgets:
                top = points[:budget]
                localized[budget] += len(match(top, regions))
                workload[budget] += len(top)
        for i, label in enumerate(labels):
            kind = label["causal_edit"]["operator"]
            totals[kind] += 1
            hits[kind] += int(i in matched)
        rows.append(
            {
                "case_id": c["case_id"],
                "matched_indices": matched,
                "findings": len(points),
                "paired_findings": len(paired),
                "paired_matches": match(paired, regions),
                "reference_hits": match([f["point_mm"] for f in reference], regions),
            }
        )
    summary = {
        **(
            {
                "extended": True,
                "unverified_files": unverified,
                "files_with_omissions": truncated,
                "review_budgets": {
                    str(n): {"localized": localized[n], "findings": workload[n]}
                    for n in budgets
                },
            }
            if extended
            else {}
        ),
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "cases": len(rows),
        "flagged": sum(bool(r["findings"]) for r in rows),
        "controls": len(controls),
        "controls_flagged": sum(bool(predictions[k]) for k in controls),
        "labels": totals.total(),
        "localized": hits.total(),
        "findings": sum(r["findings"] for r in rows),
        "cases_localized": sum(bool(r["matched_indices"]) for r in rows),
        "paired_findings": sum(r["paired_findings"] for r in rows),
        "paired_localized": sum(len(r["paired_matches"]) for r in rows),
        "reference_coincidences": sum(len(r["reference_hits"]) for r in rows),
        "by_operator": {k: [hits[k], totals[k]] for k in sorted(totals)},
    }
    (out / "score.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, indent=2)
    )
    return summary
