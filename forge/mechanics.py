"""Shared evidence gate for measured structural pilot rows, including legacy data."""

import math


def check_solution(row, *, require_moment=False):
    def scalar(value):
        return type(value) in (float, int) and math.isfinite(value)

    p, m, g = row["physics"], row["mesh"], row["geometry"]
    if not all(isinstance(item, dict) for item in (p, m, g)):
        raise ValueError("missing structural evidence")
    residuals = ["relative_residual", "relative_imbalance"]
    if require_moment or "relative_moment_imbalance" in p:
        residuals.append("relative_moment_imbalance")
    positive = (
        g.get("volume_mm3"),
        m.get("volume_mm3"),
        m.get("min_sicn"),
        p.get("energy_nmm"),
        p.get("compliance_nmm"),
        p.get("integrated_volume_mm3"),
        p.get("max_displacement_mm"),
    )
    if not (
        row["error"] is None
        and type(m.get("elements")) is int
        and m["elements"] > 0
        and all(scalar(v) and v > 0 for v in positive)
        and all(scalar(p.get(k)) and 0 <= p[k] < 1e-7 for k in residuals)
        and math.isclose(p["integrated_volume_mm3"], m["volume_mm3"])
        and math.isclose(p["compliance_nmm"], 2 * p["energy_nmm"], rel_tol=1e-6)
    ):
        raise ValueError("invalid physics evidence")
