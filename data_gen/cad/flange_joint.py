"""Clocked cross-drive flange and dimensioned M4 clearance envelopes, not threads."""

from dataclasses import dataclass

from ..program import number
from . import coupling, fastener, flange


@dataclass(frozen=True)
class Pattern(flange.Pattern):
    phase_deg: int = 0

    def centers(self, phase=0):
        return super().centers(phase + self.phase_deg * self.count / 360)


def rotate_pattern(recipe, name, phase):
    if type(phase) is not int or not 0 <= phase < 360:
        raise ValueError("invalid flange phase")
    (part,) = [v for v in recipe["parts"] if v["name"] == name]
    (feature,) = [v for v in part["program"] if v.get("repeat") == "$holes"]
    coords = feature["shape"][1:3]
    if not all("360*idx/holes" in v for v in coords):
        raise ValueError("expected circular repeat")
    recipe["dimensions"]["phase"] = phase
    feature["shape"][1:3] = [
        v.replace("360*idx/holes", "phase+360*idx/holes") for v in coords
    ]


def revise(original, edit, shaft, pcd):
    coupling.validate(original, shaft, pcd)
    if not isinstance(edit, dict) or set(edit) != {
        "holes",
        "phase",
        "plate",
        "thick",
        "flange",
    }:
        raise ValueError("expected five flange dimensions")
    dims = {**original, **{k: edit[k] for k in ("thick", "flange", "holes")}}
    coupling.validate(dims, shaft, pcd)
    if (
        type(edit["phase"]) is not int
        or not 0 <= edit["phase"] < 360
        or not 6 <= number(edit["plate"]) <= 10
        or not float(2 * edit["plate"]).is_integer()
        or dims["flange"] < pcd + 12
        or (
            dims["holes"] == original["holes"]
            and edit["phase"] * dims["holes"] % 360 == 0
        )
    ):
        raise ValueError("unmodified or out-of-range flange")
    return dims


def hardware(dims, edit, shaft, pcd, *, deep=False, extended=False, relieved=False):
    if extended and (
        not deep
        or (shaft, pcd, dims["flange"], dims["holes"]) != (18, 50, 66, 6)
        or dims["thick"] + edit["plate"] != 13.5
    ):
        raise ValueError("unsupported extended grip")
    p = Pattern(
        count=dims["holes"],
        pitch_radius=pcd / 2,
        hole_radius=2.25,
        bottom=0,
        top=dims["thick"],
        register_radius=shaft / 2,
        register_end=dims["height"],
        support="zmin",
        stock=3.30,
        phase_deg=edit["phase"],
    )
    s = fastener.Stack(
        plate=edit["plate"],
        shank=2,
        flats=7,
        head=2.8,
        washer=4.8 if extended else 0.8,
        washer_id_radius=2.2 if relieved else 2.15,
        washer_radius=4.5,
        nut=5.5 if extended else 5.2 if deep else 3.2,
        thread_envelope_gap=0.12,
        socket_radius=5.55,
        pitch=0.7,
        lengths=(30,) if extended else (22,) if deep else (20,),
        length_error=0.10,
        plate_error=0.08,
        flange_error=0.08,
        washer_error=0.04,
        nut_error=0.04,
        hole_error=0.02,
        shank_error=0.015,
        offset=0.02,
    )
    recipe = fastener.hardware(p, s)
    if extended:
        recipe["dimensions"]["plate_inner"] = 15
    recipe["dimensions"]["plate_outer"] = dims["flange"] / 2
    rotate_pattern(recipe, "plate", edit["phase"])
    return p, s, recipe
