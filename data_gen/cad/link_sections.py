"""Validated rectangular web measurements. No feature-program dimensions used."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..program import number
from ..strict import key, loads
from . import attachment, critic


def stations(start, end, z, stop, count, *, inset=6):
    if (
        type(count) is not int
        or not 3 <= count <= 65
        or len(start) != 2
        or len(end) != 2
        or number(stop) <= number(z)
    ):
        raise ValueError("invalid section request")
    a, b = (complex(*map(number, v)) for v in (start, end))
    length = abs(b - a)
    if not 0 < number(inset) < length / 2:
        raise ValueError("no web outside end zones")
    u = (b - a) / length
    points = []
    for i in range(count):
        s = inset + (length - 2 * inset) * i / (count - 1)
        point = a + u * s
        points.append([point.real, point.imag, (z + stop) / 2])
    return [u.real, u.imag, 0], points


def validate(request, result, thickness, length, *, inset=6):
    if key(request) != result["request_id"]:
        raise ValueError("unbound section measurements")
    facts = result["facts"]
    if (
        facts["solids"] != 1
        or facts["shells"] != 1
        or facts["edge_incidence_errors"]
        or facts["loose_entities"]
        or abs(facts["bounds"][5] - facts["bounds"][2] - thickness) > 1e-6
    ):
        raise ValueError("unexpected link solid")
    u, v, _ = request["axis"]
    rows = []
    for i, (point, row) in enumerate(
        zip(request["centers_mm"], result["slices"], strict=True)
    ):
        dx, dy, dz = (a - b for a, b in zip(row["centroid_mm"], point, strict=True))
        lateral = -v * dx + u * dy
        area = row["area_mm2"]
        width = area / thickness
        iz, it = row["iz_mm4"], row["it_mm4"]
        if not (
            all(
                type(x) in (int, float) and math.isfinite(x) and x > 0
                for x in (area, iz, it)
            )
            and abs(u * dx + v * dy) < 1e-5
            and abs(dz) < 1e-5
            and abs(row["itz_mm4"]) < 1e-5
            and math.isclose(iz, area * width**2 / 12, rel_tol=1e-6, abs_tol=1e-6)
            and math.isclose(it, area * thickness**2 / 12, rel_tol=1e-6, abs_tol=1e-6)
            and math.dist(row["extents_mm"], [lateral - width / 2, lateral + width / 2])
            < 1e-5
        ):
            raise ValueError("nonrectangular or inconsistent section")
        s = inset + (length - 2 * inset) * i / (len(request["centers_mm"]) - 1)
        rows.append(
            {
                **row,
                "station_mm": s,
                "remaining_mm": length - s,
                "offset_mm": lateral,
                "fibres_mm": [-width / 2, width / 2],
            }
        )
    return rows


def scan(raw, start, end, bounds, count, *, inset=6):
    z, stop = bounds[2::3]
    axis, points = stations(start, end, z, stop, count, inset=inset)
    request = {"sha256": attachment.digest(raw), "axis": axis, "centers_mm": points}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "member.step").write_bytes(raw)
        subprocess.run(
            kernel(
                root, "cad.link_section_worker", attachment.encode(request).decode()
            ),
            env=ENV,
            timeout=45,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result = loads(critic._artifact(root, "sections.json"))
    return validate(request, result, stop - z, math.dist(start, end), inset=inset)
