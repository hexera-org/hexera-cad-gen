"""Check two straight extraction paths for a STEP pair, including full separation."""

from ..program import number
from ..strict import key
from . import attachment, fit, insertion, interfaces


def starts(moving, fixed, axis, separation):
    if axis not in ("x", "y", "z") or number(separation) <= insertion.GUARD_MM:
        raise ValueError("invalid service axis or separation")
    i = "xyz".index(axis)
    for box in (moving, fixed):
        if len(box) != 6 or not all(
            number(a) < number(b) for a, b in zip(box[:3], box[3:], strict=True)
        ):
            raise ValueError("invalid service bounds")
    if moving[i + 3] <= fixed[i] or fixed[i + 3] <= moving[i]:
        raise ValueError("expected axial overlap at installed pose")
    offsets = {}
    for side, distance in [
        ("negative", fixed[i] - moving[i + 3] - separation),
        ("positive", fixed[i + 3] - moving[i] + separation),
    ]:
        vector = [0, 0, 0]
        vector[i] = distance
        offsets[side] = insertion.contract(["moving", "fixed"], ("moving", vector))
    return offsets


def check(moving, fixed, *, axis, minimum, separation, allowance=0):
    """Allowance bounds total adverse displacement of both boundaries in mm.

    It is a supplied assumption, not inferred from static journal tolerances.
    Reverse of the same path tests removal without any rotation or deformation.
    """
    if (
        number(minimum) <= 0
        or number(allowance) < 0
        or number(separation) < minimum + allowance
    ):
        raise ValueError("invalid service clearance")
    inputs = (moving, fixed)
    boxes = [interfaces.inspect(data, [])["facts"]["bounds"] for data in inputs]
    plans = starts(*boxes, axis, separation)
    target = minimum + allowance
    endpoint = fit.check_bytes(*inputs, target)
    if endpoint["status"] != "clear":
        raise ValueError("installed service clearance not established")
    paths = {}
    for side, plan in plans.items():
        result, samples = insertion.check(*inputs, 0, plan, target, endpoint)
        if result["status"] == "clear":
            if (
                samples[0]["measurement"]["distance_mm"] + insertion.GUARD_MM
                < separation
            ):
                raise ValueError("service start not separated")
            result["adjusted_bound_mm"] = result["lower_bound_mm"] - allowance
        paths[side] = {"plan": plan, "result": result, "samples": samples}
    return {
        "schema": "data-gen/service/1",
        "axis": axis,
        "bounds_mm": boxes,
        "minimum_mm": minimum,
        "separation_mm": separation,
        "allowance_mm": allowance,
        "endpoint": endpoint,
        "paths": paths,
        "status": "clear"
        if all(p["result"]["status"] == "clear" for p in paths.values())
        else "not_proven",
        "manufacturing_qualified": False,
    }


def verify(report, moving, fixed, *, axis, minimum, separation, allowance=0):
    """Recheck interval coverage against the original STEP pair and external policy."""
    inputs = (moving, fixed)
    endpoint = report["endpoint"]
    if (
        report["schema"] != "data-gen/service/1"
        or report["manufacturing_qualified"] is not False
        or report["axis"] != axis
        or report["minimum_mm"] != minimum
        or report["allowance_mm"] != allowance
        or report["separation_mm"] != separation
        or number(minimum) <= 0
        or number(allowance) < 0
        or number(separation) < minimum + allowance
        or report["status"] not in ("clear", "not_proven")
        or endpoint["step_sha256"] != [attachment.digest(v) for v in inputs]
        or endpoint["minimum_mm"] != minimum + allowance
        or endpoint["status"] != "clear"
        or set(report["paths"]) != {"negative", "positive"}
    ):
        raise ValueError("unbound service evidence")
    # Regenerate the kernel samples, not just a coverage certificate based
    # on potentially modified distances in the saved report.
    fresh = check(
        *inputs, axis=axis, minimum=minimum, separation=separation, allowance=allowance
    )
    if key(fresh) != key(report):
        raise ValueError("invalid service path")
    return key(report)
