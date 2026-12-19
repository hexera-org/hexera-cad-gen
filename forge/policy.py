"""Keep eligibility, observation, and experimental mesh quality distinct."""

import math


def over_budget(bounds, size):
    return (
        math.prod(max(1, (bounds[i + 3] - bounds[i]) / size) for i in range(3)) > 100000
    )


def selection(row, size, research):
    if size is None:
        return "not_requested"
    if row["status"] == "unverified":
        return "unverified_cad"
    if row["status"] != "pass" and not research:
        return "policy_skip"
    checks = row["checks"]
    facts = row["facts"]
    if (
        facts["solids"] < 1
        or facts["volume_mm3"] <= 0
        or facts["area_mm2"] <= 0
        or any(checks[k]["status"] != "pass" for k in ("closed_incidence", "roundtrip"))
    ):
        return "structural_skip"
    if over_budget(facts["bounds"], size):
        return "budget_skip"
    return "attempt"


def experiment(size, research):
    return {
        "size_mm": size,
        "selection": "research" if research else "gated",
        "algorithm3d": 1,
        "threads": 1,
        "seed": 1,
        "order": 1,
    }


def eligibility(row, *, legacy=False):
    if row["status"] != "pass":
        return "cad_rejected" if row["status"] == "fail" else "unverified"
    if row["mesh_outcome"] == "not_requested":
        return "cad_only"
    if row["mesh_outcome"] != "measured":
        return "unverified"
    audit = row["mesh"]["audit"]
    reverse = audit.get("containment", {}).get("status", "pass" if legacy else None)
    if (
        "rectangular_pocket" in row.get("checks", {})
        and reverse == "pass"
        and audit.get("containment", {}).get("rectangular_pocket", {}).get("status")
        != "pass"
    ):
        return "unverified"
    if (
        audit["status"] != "pass"
        or audit["local"]["status"] != "no_witness"
        or reverse == "review"
    ):
        return "review"
    if reverse != "pass":
        return "unverified"
    return "screened"
