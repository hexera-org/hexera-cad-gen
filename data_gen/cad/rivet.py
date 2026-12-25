"""Permanent formed-end alternative for two-plate straight journal pins."""

from copy import deepcopy

from . import product


def headed(recipe):
    updated = deepcopy(recipe)
    parts, frames, motion = product._layout(recipe)
    if frames or motion["kind"] != "fourbar" or motion["drive_pins"] or len(parts) != 8:
        raise ValueError("expected world-coordinate four-bar")
    for pivot in motion["pivots"]:
        name = pivot["shaft"]
        (part,) = [p for p in updated["parts"] if p["name"] == name]
        (step,) = part["program"]
        kind, x, y, _, _, radius = step["shape"]
        if kind != "z" or step["op"] != "add" or parts[name][0][0]["shape"][-1] != 2.5:
            raise ValueError("expected plain 5 mm pin")
        low, high = sorted(
            parts[k][1]["public"]["bounds"][2::3] for k, _, _ in pivot["bearings"]
        )
        if not high[0] > low[1]:
            raise ValueError("unexpected plate stack")
        a, b = low[0] - 0.25, high[1] + 0.25

        def offset(value, delta):
            if isinstance(value, str) and value.startswith("$"):
                return f"={value[1:]}{delta:+}"
            if type(value) in (int, float):
                return value + delta
            raise ValueError("unsupported center")

        step["shape"] = ["z", x, y, a, b - a, radius]
        part["bounds"] = [
            offset(x, -3.6),
            offset(y, -3.6),
            a - 1.25,
            offset(x, 3.6),
            offset(y, 3.6),
            b + 1.25,
        ]
        for label, z in [("factory_head", a - 1.25), ("formed_head", b)]:
            part["program"].append(
                {"op": "add", "id": label, "shape": ["z", x, y, z, 1.25, 3.6]}
            )
    return updated
