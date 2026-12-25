"""Synthetic through-bolt stacks. Smooth thread envelopes, not a load rating."""

import math
from dataclasses import asdict, dataclass

from ..program import number


@dataclass(frozen=True)
class Stack:
    plate: float = 6
    shank: float = 3
    flats: float = 10
    head: float = 4
    washer: float = 1.6
    washer_id_radius: float = 3.6
    washer_radius: float = 6.5
    nut: float = 5
    thread_envelope_gap: float = 0.15
    socket_radius: float = 7.5
    pitch: float = 1
    lengths: tuple = (20, 22, 24, 26, 28)
    length_error: float = 0.1
    plate_error: float = 0.1
    flange_error: float = 0.1
    washer_error: float = 0.05
    nut_error: float = 0.05
    hole_error: float = 0.05
    shank_error: float = 0.03
    offset: float = 0.15

    def __post_init__(self):
        for name, value in asdict(self).items():
            if name != "lengths" and (
                number(value) < 0
                or (value == 0 and not name.endswith("_error") and name != "offset")
            ):
                raise ValueError("invalid stack dimension")
        if (
            not isinstance(self.lengths, tuple)
            or not 1 <= len(self.lengths) <= 32
            or any(number(v) <= self.length_error for v in self.lengths)
            or self.plate <= self.plate_error
            or self.washer <= self.washer_error
            or self.nut <= self.nut_error
            or self.shank <= self.shank_error
            or self.shank + self.thread_envelope_gap >= self.washer_id_radius
            or self.washer_id_radius + self.offset >= self.flats / 2
            or self.flats / math.sqrt(3) > self.washer_radius
            or self.socket_radius < self.washer_radius + self.offset
        ):
            raise ValueError("incompatible fastener geometry")


def plan(pattern, stack):
    """Select the shortest candidate satisfying both projection limits at all corners."""
    s = stack
    thickness = pattern.top - pattern.bottom
    if pattern.support != "zmin" or thickness <= s.flange_error:
        raise ValueError("expected lower backing face")
    if (
        s.washer_radius + s.offset > pattern.hole_radius + pattern.stock
        or s.socket_radius > pattern.hole_radius + pattern.stock
        or s.socket_radius >= pattern.pitch_radius * math.sin(math.pi / pattern.count)
    ):
        raise ValueError("insufficient seat or tool space")
    radial = (
        min(pattern.hole_radius - s.hole_error, s.washer_id_radius)
        - s.shank
        - s.shank_error
        - s.offset
    )
    if radial < 0.1:
        raise ValueError("insufficient shank clearance")
    grip = thickness + s.plate + 2 * s.washer
    error = (
        s.length_error
        + s.flange_error
        + s.plate_error
        + 2 * s.washer_error
        + s.nut_error
    )
    choices = []
    for length in sorted(set(s.lengths)):
        projection = length - grip - s.nut
        low, high = projection - error, projection + error
        choices.append(
            {
                "length_mm": length,
                "projection_mm": [low, high],
                "accepted": low >= s.pitch and high <= 3 * s.pitch,
            }
        )
    selected = next((c for c in choices if c["accepted"]), None)
    if not selected:
        raise ValueError("no feasible bolt length")
    return {
        "grip_mm": grip,
        "min_radial_mm": radial,
        "candidates": choices,
        "selected": selected,
        "threads_modeled": False,
        "manufacturing_qualified": False,
    }


def hardware(pattern, stack):
    """Editable local stock, one master for both washers and all stations."""
    s = stack
    length = plan(pattern, s)["selected"]["length_mm"]
    p = pattern
    dims = {
        "length": length,
        "shank": s.shank,
        "head": s.head,
        "washer": s.washer,
        "inner": s.washer_id_radius,
        "outer": s.washer_radius,
        "flats": s.flats,
        "nut": s.nut,
        "clearance": s.thread_envelope_gap,
        "corner": "=flats/(2*cos(30))",
        "plate": s.plate,
        "pitch_radius": p.pitch_radius,
        "holes": p.count,
        "bore": p.hole_radius,
        "plate_inner": p.register_radius + 2,
        "plate_outer": p.pitch_radius + p.hole_radius + p.stock + 1,
    }
    if dims["plate_inner"] >= p.pitch_radius - p.hole_radius - p.stock:
        raise ValueError("insufficient backing plate land")

    def part(name, bounds, shapes, core):
        return {
            "name": name,
            "bounds": bounds,
            "program": [
                {
                    "id": f"op_{i}",
                    "op": op,
                    "shape": shape,
                    **({"repeat": "$holes"} if name == "plate" and i else {}),
                }
                for i, (op, shape) in enumerate(shapes)
            ],
            "regions": [{"id": "stock", "expect": "material", "shape": core}],
        }

    return {
        "dimensions": dims,
        "parts": [
            part(
                "bolt",
                ["=-corner", "=-flats/2", "=-length", "$corner", "=flats/2", "$head"],
                [
                    ("add", ["prism", 0, 0, 0, "$corner", "$head", 6, 0]),
                    ("add", ["z", 0, 0, "=-length", "$length", "$shank"]),
                ],
                ["z", 0, 0, "=-length/2", "=length/4", "=shank/2"],
            ),
            part(
                "washer",
                ["=-outer", "=-outer", 0, "$outer", "$outer", "$washer"],
                [("add", ["ring_z", 0, 0, 0, "$washer", "$inner", "$outer"])],
                ["ring_z", 0, 0, 0, "$washer", "$inner", "$outer"],
            ),
            part(
                "nut",
                ["=-corner", "=-flats/2", 0, "$corner", "=flats/2", "$nut"],
                [
                    ("add", ["prism", 0, 0, 0, "$corner", "$nut", 6, 0]),
                    ("cut", ["z", 0, 0, -1, "=nut+2", "=shank+clearance"]),
                ],
                ["ring_z", 0, 0, 0, "$nut", "$inner", "=flats/2-0.01"],
            ),
            part(
                "plate",
                [
                    "=-plate_outer",
                    "=-plate_outer",
                    "=0-plate",
                    "$plate_outer",
                    "$plate_outer",
                    0,
                ],
                [
                    (
                        "add",
                        [
                            "ring_z",
                            0,
                            0,
                            "=-plate",
                            "$plate",
                            "$plate_inner",
                            "$plate_outer",
                        ],
                    ),
                    (
                        "cut",
                        [
                            "z",
                            "=pitch_radius*cos(360*idx/holes)",
                            "=pitch_radius*sin(360*idx/holes)",
                            "=-plate-1",
                            "=plate+2",
                            "$bore",
                        ],
                    ),
                ],
                [
                    "ring_z",
                    0,
                    0,
                    "=-plate",
                    "$plate",
                    "$plate_inner",
                    "=pitch_radius-bore-0.1",
                ],
            ),
        ],
    }


def layout(pattern, stack):
    """Instances and required facing areas, ordered from nut to bolt head."""
    s = stack
    p = pattern
    plan(p, s)
    bottom = p.bottom - s.plate
    placements = {"plate": ("plate", [0, 0, p.bottom])}
    land = math.pi * (s.washer_radius**2 - max(s.washer_id_radius, p.hole_radius) ** 2)
    bearing = math.pi * ((s.flats / 2) ** 2 - s.washer_id_radius**2)
    seats = [("plate", "housing", p.bottom, land * p.count)]
    for i, (x, y) in enumerate(p.centers()):
        low, high, bolt, nut = (
            f"{tag}_{i}" for tag in ("lower", "upper", "bolt", "nut")
        )
        placements[low] = ("washer", [x, y, bottom - s.washer])
        placements[high] = ("washer", [x, y, p.top])
        placements[bolt] = ("bolt", [x, y, p.top + s.washer])
        placements[nut] = ("nut", [x, y, bottom - s.washer - s.nut])
        seats.extend(
            [
                (nut, low, bottom - s.washer, bearing),
                (low, "plate", bottom, land),
                ("housing", high, p.top, land),
                (high, bolt, p.top + s.washer, bearing),
            ]
        )
    return placements, seats
