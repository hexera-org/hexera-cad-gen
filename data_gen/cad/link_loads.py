"""Quasi-static planar four-bar screening. Units: N, mm, MPa, g, radians."""

import cmath
import math
from dataclasses import asdict, dataclass

from . import fourbar


@dataclass(frozen=True)
class Policy:
    forces_n: tuple = (25, 50, 100, 200)
    intervals: int = 100
    stations: int = 17
    modulus_mpa: float = 70000
    plate_limit_mpa: float = 240
    bearing_limit_mpa: float = 120
    pin_shear_limit_mpa: float = 150
    plate_density_g_cm3: float = 2.7
    pin_density_g_cm3: float = 7.8
    factor: float = 1.5

    def __post_init__(self):
        if (
            type(self.intervals) is not int
            or not 2 <= self.intervals <= 1000
            or type(self.stations) is not int
            or not 3 <= self.stations <= 65
            or self.stations % 2 == 0
            or not isinstance(self.forces_n, tuple)
            or not 1 <= len(self.forces_n) <= 12
        ):
            raise ValueError("invalid load grid")
        values = asdict(self)
        forces = values.pop("forces_n")
        if (
            not all(
                type(x) in (int, float) and 0 < x <= 1e7
                for x in (*forces, *values.values())
            )
            or self.factor < 1
            or tuple(sorted(set(forces))) != forces
        ):
            raise ValueError("invalid load policy")


def cross(a, b):
    return (a.conjugate() * b).imag


def equilibrium(metrics, attachment, theta, force):
    """Signed tension is positive. The load follows the tangent at the horn hole."""
    a, _, _, d = (complex(*p) for p in metrics["axes_mm"])
    pose = fourbar.solve(metrics, theta)
    b, c = complex(*pose["b_mm"]), complex(*pose["c_mm"])
    r = (complex(*attachment) - d) * cmath.exp(1j * pose["rocker"])
    e = (c - b) / abs(c - b)
    arm = cross(c - d, e)
    if abs(arm) < 1e-6 or abs(r) < 1e-6 or not math.isfinite(force):
        raise ValueError("invalid force or moment arm")
    applied = force * 1j * r / abs(r)
    tension = cross(r, applied) / arm
    drive = -tension * cross(b - a, e)
    reaction_a = -tension * e
    reaction_d = tension * e - applied
    # Virtual work check with an independently differenced hole trajectory.
    low, high = metrics["limits_rad"]
    h = min(1e-5, (high - low) / 8)
    if not low <= theta <= high or h < 1e-9:
        raise ValueError("invalid load angle")

    def point(t):
        return (complex(*attachment) - d) * cmath.exp(
            1j * fourbar.solve(metrics, t)["rocker"]
        )

    if low + h <= theta <= high - h:
        velocity = (point(theta + h) - point(theta - h)) / (2 * h)
    else:
        step = h if theta < low + h else -h
        velocity = (-3 * r + 4 * point(theta + step) - point(theta + 2 * step)) / (
            2 * step
        )
    error = abs(drive + (applied.conjugate() * velocity).real)
    if not error <= 1e-6 * max(1, abs(drive), abs(force) * abs(r)):
        raise ValueError("inconsistent four-bar work")
    return {
        "rod_n": tension,
        "input_nmm": drive,
        "output_nmm": cross(r, applied),
        "pin_n": [abs(reaction_a), abs(tension), abs(tension), abs(reaction_d)],
        "work_residual_nmm": error,
        "angle_deg": math.degrees(theta),
        "forces": {
            "lever": tension * e * abs(b - a) / (b - a),
            "rod": complex(tension, 0),
            "horn": -tension * e * abs(c - d) / (c - d),
            "output": complex(0, force),
        },
    }


def stress(section, force):
    """Force and cut centroid in local axes parallel/normal to the member."""
    arm = complex(section["remaining_mm"], -section["offset_mm"])
    moment = cross(arm, force)
    direct = force.real / section["area_mm2"]
    extreme = [direct - moment * y / section["iz_mm4"] for y in section["fibres_mm"]]
    return {
        "normal_mpa": max(map(abs, extreme)),
        "moment_nmm": moment,
        "axial_mpa": direct,
    }


def required_width(section, force, allowable):
    """Centered widening at fixed thickness, centroid, station and load path."""
    width = section["fibres_mm"][1] - section["fibres_mm"][0]
    if not all(
        math.isfinite(x) and x > 0 for x in (width, allowable, section["area_mm2"])
    ):
        raise ValueError("invalid sizing input")
    thickness = section["area_mm2"] / width
    axial = abs(force.real)
    bending = abs(stress(section, force)["moment_nmm"])
    # sigma = |N|/(t*w) + 6|M|/(t*w*w). Solve the positive root.
    return (axial + math.sqrt(axial**2 + 24 * allowable * thickness * bending)) / (
        2 * allowable * thickness
    )


def size_webs(row, policy, target):
    """Worst required width at each original section, not an edited design."""
    if target not in policy.forces_n:
        raise ValueError("unsupported sizing load")
    result = {}
    for name, sections in row["sections"].items():
        result[name] = [
            {
                "station_mm": s["station_mm"],
                "width_mm": s["fibres_mm"][1] - s["fibres_mm"][0],
                "minimum_width_mm": 0.0,
            }
            for s in sections
        ]
    # Normal stress is symmetric in load direction. Recompute the free body
    # once per angle; the governing angle need not be the same at each cut.
    for sample in row["unit_travel"]:
        if sample["direction"] < 0:
            continue
        theta = math.radians(sample["angle_deg"])
        lo, hi = row["metrics"]["limits_rad"]
        forces = equilibrium(
            row["metrics"], row["output_mm"], min(hi, max(lo, theta)), target
        )["forces"]
        for name, sections in row["sections"].items():
            for cut, item in zip(sections, result[name], strict=True):
                width = required_width(
                    cut, forces[name], policy.plate_limit_mpa / policy.factor
                )
                if width > item["minimum_width_mm"]:
                    item.update(minimum_width_mm=width, angle_deg=sample["angle_deg"])
    for items in result.values():
        for item in items:
            item["deficit_mm"] = max(0, item["minimum_width_mm"] - item["width_mm"])
    return result


def column(rows, length, policy):
    """Equivalent uniform pin-ended column, using the weakest sampled inertia."""
    weak = min(min(row["iz_mm4"], row["it_mm4"]) for row in rows)
    area = min(row["area_mm2"] for row in rows)
    if min(weak, area, length) <= 0:
        raise ValueError("nonpositive column property")
    return {
        "weak_i_mm4": weak,
        "minimum_area_mm2": area,
        "euler_n": math.pi**2 * policy.modulus_mpa * weak / length**2,
        "axial_stiffness_n_mm": policy.modulus_mpa * area / length,
    }


def compliance(rows, force, modulus):
    """Unit-load work in the sampled web only, trapezoidal integration."""
    total = 0.0
    previous = None
    for cut in rows:
        m = stress(cut, force)["moment_nmm"]
        density = (force.real**2 / cut["area_mm2"] + m * m / cut["iz_mm4"]) / modulus
        if previous is not None:
            s, prior = previous
            width = cut["station_mm"] - s
            if not width > 0:
                raise ValueError("unordered section stations")
            total += width * (prior + density) / 2
        previous = (cut["station_mm"], density)
    return total


def screen(metrics, attachment, sections, pins, policy):
    if (
        len(pins) != 4
        or len({pin["name"] for pin in pins}) != 4
        or any(
            not pin["lands_mm"]
            or not all(
                type(x) in (int, float) and math.isfinite(x) and x > 0
                for x in (pin["diameter_mm"], *pin["lands_mm"].values())
            )
            for pin in pins
        )
        or set(sections) != {"lever", "horn", "rod", "output"}
        or any(len(rows) != policy.stations for rows in sections.values())
    ):
        raise ValueError("incomplete structural measurements")
    col = column(sections["rod"], metrics["lengths_mm"][1], policy)
    lo, hi = metrics["limits_rad"]
    angles = sorted(
        {
            0.0,
            lo,
            hi,
            *(
                lo + (hi - lo) * i / policy.intervals
                for i in range(1, policy.intervals)
            ),
        }
    )
    peaks = {}
    travel = []

    def record(mode, ratio, row, **extra):
        if not math.isfinite(ratio) or ratio < 0:
            raise ValueError("invalid stress ratio")
        if mode not in peaks or ratio > peaks[mode]["per_n"]:
            peaks[mode] = {
                "per_n": ratio,
                "angle_deg": row["angle_deg"],
                "direction": row["direction"],
                **extra,
            }

    # Linear model: compute each sign for 1 N and scale only after the
    # compression-only check. A tension case cannot buckle the rod.
    for direction in (-1, 1):
        for theta in angles:
            row = equilibrium(metrics, attachment, theta, direction)
            row["direction"] = direction
            forces = row.pop("forces")
            row["web_compliance_mm_per_n"] = math.fsum(
                compliance(values, forces[name], policy.modulus_mpa)
                for name, values in sections.items()
            )
            travel.append(row)
            compression = max(0, -row["rod_n"])
            record(
                "rod_buckling",
                compression / col["euler_n"],
                row,
                compression_n_per_n=compression,
            )
            for name, values in sections.items():
                for cut in values:
                    result = stress(cut, forces[name])
                    record(
                        name + "_normal",
                        result["normal_mpa"] / policy.plate_limit_mpa,
                        row,
                        station_mm=cut["station_mm"],
                        mpa_per_n=result["normal_mpa"],
                    )
            for pin, load in zip(pins, row["pin_n"], strict=True):
                diameter = pin["diameter_mm"]
                shear = 4 * load / (math.pi * diameter**2)
                record(
                    "single_shear",
                    shear / policy.pin_shear_limit_mpa,
                    row,
                    pin=pin["name"],
                    mpa_per_n=shear,
                )
                for member, land in pin["lands_mm"].items():
                    bearing = load / (diameter * land)
                    record(
                        "bearing",
                        bearing / policy.bearing_limit_mpa,
                        row,
                        pin=pin["name"],
                        member=member,
                        mpa_per_n=bearing,
                    )
    mode = max(peaks, key=lambda k: peaks[k]["per_n"])
    capacity = 1 / (peaks[mode]["per_n"] * policy.factor)
    cases = []
    for force in policy.forces_n:
        ratios = {k: v["per_n"] * force * policy.factor for k, v in peaks.items()}
        failures = sorted(k for k, v in ratios.items() if v > 1)
        cases.append(
            {
                "force_n": force,
                "status": "reject" if failures else "pass",
                "failures": failures,
                "utilization": ratios,
            }
        )
    return {
        "limiting_mode": mode,
        "screen_limit_n": capacity,
        "critical": peaks,
        "column": col,
        "cases": cases,
        "unit_travel": travel,
        "peak_rod_n_per_n": max(abs(row["rod_n"]) for row in travel),
        "peak_web_compliance_mm_per_n": max(
            row["web_compliance_mm_per_n"] for row in travel
        ),
        "peak_input_nmm_per_n": max(abs(row["input_nmm"]) for row in travel),
        "manufacturing_qualified": False,
    }
