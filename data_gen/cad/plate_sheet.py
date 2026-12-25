"""Inspection-only drawing and part counts from installed flange evidence."""

import math

from . import face_drive, journal


def dimensions(joint):
    walls = joint["assembly"]["walls"]["plate"]
    journal.validate_walls(walls)
    d = joint["hardware_recipe"]["dimensions"]
    pockets = []
    if "lug_radius" in d:
        points = face_drive.centers(
            2 * d["pitch_radius"], d["holes"], d["phase"], shift=d.get("lug_inset", 1.5)
        )
        pockets = face_drive.lands(
            walls, points, pocket=True, profile=face_drive.Profile.read(d)
        )
    if (
        len(walls) != d["holes"] + 2 + len(pockets)
        or len(joint["stations"]) != d["holes"]
    ):
        raise ValueError("unexpected plate pattern")
    pending = list(walls)
    for wall in pockets:
        pending.remove(wall)

    def take(inner, xy, r):
        (wall,) = [
            w
            for w in pending
            if w["axis"] == "z"
            and w["inward"] is inner
            and abs(w["radius_mm"] - r) < 1e-5
            and math.dist(w["rims_mm"][0], [*xy, -d["plate"]]) < 1e-5
            and math.dist(w["rims_mm"][1], [*xy, 0]) < 1e-5
        ]
        pending.remove(wall)
        return wall

    outer = take(False, [0, 0], d["plate_outer"])
    bore = take(True, [0, 0], d["plate_inner"])
    holes = []
    for i, station in enumerate(joint["stations"]):
        angle = math.radians(d["phase"]) + math.tau * i / d["holes"]
        expected = [d["pitch_radius"] * f(angle) for f in (math.cos, math.sin)]
        if math.dist(station["xy_mm"], expected) > 1e-5:
            raise ValueError("unexpected drill coordinates")
        w = take(True, expected, d["bore"])
        holes.append([*w["rims_mm"][0][:2], 2 * w["radius_mm"]])
    return {
        "od": 2 * outer["radius_mm"],
        "id": 2 * bore["radius_mm"],
        "thickness": -outer["rims_mm"][0][2],
        "pcd": 2 * math.hypot(*holes[0][:2]),
        "holes": holes,
        **(
            {"pocket_depth": -pockets[0]["rims_mm"][0][2]}
            if "lug_target_um" in d
            else {}
        ),
        **(
            {"pockets": [[*w["rims_mm"][1][:2], 2 * w["radius_mm"]] for w in pockets]}
            if pockets
            else {}
        ),
    }


def render(joint):
    plate = dimensions(joint)
    holes = plate["holes"]
    scale = 364 / plate["od"]
    page = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 590" width="900" height="590">',
        '<rect width="900" height="590" fill="white"/>',
        '<g font-family="monospace" fill="#132c42" font-size="16">',
        '<text x="32" y="40" font-size="22">MATING PLATE / INSTALLED STEP</text>',
        '<text x="540" y="40" fill="#9a301d">HOLD — NOT FOR MANUFACTURE</text>',
        '<text x="32" y="75">View from +Z · dimensions in mm · not to scale</text>',
        '<g transform="translate(245 298)" stroke="#183849" stroke-width="2">',
        '<circle r="182" fill="#e7eff2"/>',
        f'<circle r="{plate["id"] * scale / 2:.4f}" fill="white"/>',
        f'<circle r="{plate["pcd"] * scale / 2:.4f}" stroke="#48778b" stroke-dasharray="7 4" fill="none"/>',
        '<path d="M-200 0 H200 M0 -200 V200" stroke-dasharray="10 3 2 3" stroke-width="1"/>',
        '<g stroke="none"><text x="205" y="5">+X</text><text x="8" y="-196">+Y</text></g>',
    ]
    for i, (x, y, dia) in enumerate(holes, 1):
        page.append(
            f'<circle cx="{scale * x:.4f}" cy="{-scale * y:.4f}" r="{scale * dia / 2:.4f}" fill="white"/>'
        )
        page.append(
            f'<text stroke="none" text-anchor="middle" x="{scale * x:.4f}" y="{5 - scale * y:.4f}">{i}</text>'
        )
    for x, y, dia in plate.get("pockets", []):
        if "mouth_chamfer_mm" in joint:
            page.append(
                f'<circle cx="{scale * x:.4f}" cy="{-scale * y:.4f}" r="{scale * (dia / 2 + joint["mouth_chamfer_mm"]):.4f}" fill="white"/>'
            )
        page.append(
            f'<circle cx="{scale * x:.4f}" cy="{-scale * y:.4f}" r="{scale * dia / 2:.4f}" fill="#f5c071"/>'
        )
    page.append("</g>")
    lines = [
        f"OD {plate['od']:.2f}    ID {plate['id']:.2f}",
        f"Thickness {plate['thickness']:.2f}    PCD {plate['pcd']:.2f}",
        "Origin: plate bore axis",
        "+X along cross-pin toward keeper",
        "No.       X          Y        Ø THRU",
    ]
    lines.extend(
        f"{i:02}   {x:9.3f}  {y:9.3f}  {dia:8.2f}"
        for i, (x, y, dia) in enumerate(holes, 1)
    )
    if "pockets" in plate:
        lines.append(f"BLIND from +Z / depth {plate.get('pocket_depth', 3.4):.2f}")
        precision = 3 if "pocket_depth" in plate else 2
        lines.extend(
            f"{x:9.3f} {y:9.3f} Ø{dia:.{precision}f}" for x, y, dia in plate["pockets"]
        )
    for i, line in enumerate(lines):
        page.append(
            f'<text xml:space="preserve" x="494" y="{134 + (26 if "pockets" in plate else 31) * i}">{line}</text>'
        )
    if "mouth_chamfer_mm" in joint:
        page.append(
            '<text x="32" y="497">Pockets: mouth C0.20 × 45° · floor R0.20</text>'
        )
    page.extend(
        [
            '<text x="32" y="525">Nominal geometry only. Material, finish and tolerances not specified.</text>',
            f'<text x="32" y="558" font-size="13">Assembly SHA-256: {joint["assembly_sha256"]}</text>',
            "</g></svg>",
        ]
    )
    return "\n".join(page).encode()


def bom(joint):
    n = len(joint["stations"])
    parts = {"hub", "shaft", "pin", "keeper", "plate"}
    expected = parts | {
        f"{kind}_{i}" for kind in ("bolt", "nut", "upper", "lower") for i in range(n)
    }
    if joint["members"].keys() != expected:
        raise ValueError("incomplete bill of materials")
    rows = ["item,quantity,dimensional_reference,release"]
    rows.extend(f"{part},1,custom,HOLD" for part in sorted(parts))
    d = joint["hardware_recipe"]["dimensions"]
    if "lug_inset" in d:
        rows.extend(
            [
                f"4x{d['length']} screw envelope,{n},custom synthetic,HOLD",
                f"{d['nut']} mm deep nut envelope,{n},custom synthetic,HOLD",
                f"4.4 ID x 9 OD x {d['washer']} bearing ring,{2 * n},custom,HOLD",
            ]
        )
        return ("\n".join(rows) + "\n").encode()
    if (d["length"], d["nut"], d["washer"]) == (30, 5.5, 4.8):
        rows.extend(
            [
                f"4x30 screw envelope,{n},custom synthetic,HOLD",
                f"5.5 mm deep nut envelope,{n},custom synthetic,HOLD",
                f"4.3 ID x 9 OD x 4.8 spacer,{2 * n},custom,HOLD",
            ]
        )
        return ("\n".join(rows) + "\n").encode()
    if (d["length"], d["nut"]) == (22, 5.2):
        rows.extend(
            [
                f"4x22 screw envelope,{n},custom synthetic,HOLD",
                f"5.2 mm deep nut envelope,{n},custom synthetic,HOLD",
                f"M4 washer,{2 * n},Fabory 51420.040.001,HOLD",
            ]
        )
        return ("\n".join(rows) + "\n").encode()
    rows.extend(
        [
            f"M4x20 hex screw envelope,{n},Fabory 51010.040.020,HOLD",
            f"M4 nut envelope,{n},Fabory 51080.040.001,HOLD",
            f"M4 washer,{2 * n},Fabory 51420.040.001,HOLD",
        ]
    )
    return ("\n".join(rows) + "\n").encode()
