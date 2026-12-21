"""Independent housing metrology. Only STEP observations and the brief enter here."""

from math import atan2, dist, isclose, pi, remainder

import gmsh


def section(p):
    """Intersect the reimported solid with Y=0. No projected hidden edges."""
    model = gmsh.model
    occ = model.occ
    plane = occ.addRectangle(-65, -6, 0, 130, 38)
    occ.rotate([(2, plane)], 0, 0, 0, 1, 0, 0, pi / 2)
    faces, _ = occ.intersect([(2, plane)], model.getEntities(3))
    occ.synchronize()
    # Two outer rim strips, two inner webs. Calculate by axial layers.
    rim = 5 * (11 - 3.3) + 7 * (11 - 5.5)
    web = (
        12 * (p["pcd"] - p["seat"]) / 2
        + 3 * 8
        + 6 * 4
        + 6 * (p["depth"] - 6)
        - 0.5
        - 3 * 2
        - 5 * 3.3
        - 7 * 5.5
    )
    faces.sort(key=lambda face: occ.getCenterOfMass(*face)[0])
    contours = []
    areas = []
    if len(faces) != 4:
        raise ValueError("section islands")
    for face, target in zip(faces, (rim, web, web, rim), strict=True):
        area = occ.getMass(*face)
        if not isclose(area, target, abs_tol=1e-6, rel_tol=0):
            raise ValueError("section area")
        areas.append(area)
        # A diametral section of these turned and drilled features is polygonal.
        adjacency = {}
        for edge in model.getBoundary([face], oriented=False):
            if model.getType(*edge) != "Line":
                raise ValueError("nonlinear section")
            a, b = model.getBoundary([edge], oriented=False)
            adjacency.setdefault(a, []).append(b)
            adjacency.setdefault(b, []).append(a)
        start = min(adjacency)
        point = start
        loop = []
        while point in adjacency:
            x, _, z = model.getValue(*point, [])
            loop.append((x, z))
            a, b = adjacency.pop(point)
            point = a if a in adjacency else b
            if not adjacency and start in (a, b):
                point = start
        if adjacency or point != start:
            raise ValueError("open section")
        contours.append(loop)
    return areas, contours


def drawing(p, contours, faces):
    """Section polygons from OCC, annotations in millimetres."""
    outlines = []
    for loop in contours:
        coords = " ".join(f"{480 + 7 * x:.3f},{322 - 7 * z:.3f}" for x, z in loop)
        outlines.append(f'<polygon points="{coords}"/>')
    rules = check(p, faces)
    seat = round(rules["seat_diameter_mm"]["measured"], 5)
    depth = round(rules["seat_depth_mm"]["measured"], 5)
    pitch = round(rules["bolt_0_pcd_mm"]["measured"], 5)
    left, right = 480 - 3.5 * seat, 480 + 3.5 * seat
    x = 480 + 3.5 * pitch
    top = 322 - 7 * (depth + 6)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 510" width="960" height="510" font-family="sans-serif">
<title>Piloted bearing housing | diametral section through opposing bolt axes</title>
<defs><pattern id="cut" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#d6e9ef"/><path d="M-1 1L1 -1M0 8L8 0M7 9L9 7" stroke="#78a5b5"/></pattern></defs>
<rect width="960" height="510" fill="#f8fafb"/><rect width="960" height="58" fill="#123549"/>
<g fill="white"><text x="36" y="37" font-size="21" font-weight="bold">PILOTED BEARING HOUSING</text><text x="924" y="36" text-anchor="end" font-size="15">STEP SECTION   /   Y = 0   /   mm</text></g>
<g fill="url(#cut)" stroke="#123549" stroke-width="2" stroke-linejoin="round">{"".join(outlines)}</g>
<path stroke="#628599" stroke-dasharray="14 4 3 4" d="M480 72V365 M{x} 210V365 M{960 - x} 210V365"/>
<g stroke="#ac471e" stroke-width="1.5" fill="none">
<path d="M{left} 216H{right} M{left} 216l9 -4v8z M{right} 216l-9 -4v8z"/>
<path d="M{left - 4} {top + 4}L{left - 55} 98H54 M{x + 38.5} 260L{x + 66} 180H905 M{right + 59.5} 308L{right + 92} 386H902 M{left - 14} 343L{left - 48} 386H54"/>
</g>
<g font-size="16" fill="#813814"><text x="54" y="90">1 × 45° entry</text><text x="905" y="170" text-anchor="end">6 × Ø11 recess, 7 deep</text>
<text x="54" y="408">3 long register</text><text x="902" y="408" text-anchor="end">3 wide × 2 deep face groove</text></g>
<rect x="400" y="164" width="160" height="43" fill="#f8fafb"/><g text-anchor="middle" fill="#123549"><text x="480" y="184" font-size="21" font-weight="bold">Ø{seat:.0f} seat</text><text x="480" y="203" font-size="15">{depth:.0f} deep incl. lead</text></g>
<path d="M36 438H924" stroke="#9bb2bf"/><text x="36" y="477" font-size="17" fill="#123549">6 × Ø6.6 through  ·  Ø{pitch:.0f} bolt circle  ·  60° pitch</text><text x="924" y="477" font-size="14" fill="#456678" text-anchor="end">Nominal geometry only  /  not a production drawing</text>
</svg>\n"""


def check(p, faces):
    report = {}

    def exact(label, value, target):
        if not isclose(value, target, abs_tol=1e-6, rel_tol=0):
            raise ValueError(label)
        report[label] = {"measured": value, "required": target}

    def minimum(label, value, limit):
        if not value >= limit - 1e-6:
            raise ValueError(label)
        report[label] = {"measured": value, "minimum": limit}

    def center(key):
        return faces[key]["center_mm"]

    def radius(key):
        return faces[key]["extent_mm"][0] / 2

    def z(key):
        return center(key)[2]

    seat = "seat:bearing_fit"
    origin = center(seat)[:2]
    for key in (
        "pilot:register",
        "hub:outside",
        "groove:outer",
        "groove:inner",
        "passage:shaft_clearance",
        "flange:rim",
    ):
        exact(key + "_offset_mm", dist(origin, center(key)[:2]), 0)
    exact("seat_diameter_mm", 2 * radius(seat), p["seat"])
    exact("seat_straight_mm", faces[seat]["extent_mm"][2], p["depth"] - 1)
    exact("seat_depth_mm", z("lead:entry_face") - z("seat:shoulder"), p["depth"])
    exact("groove_depth_mm", z("groove:floor") - z("flange:outer_contact"), 2)
    exact("groove_width_mm", radius("groove:outer") - radius("groove:inner"), 3)
    minimum("register_land_mm", radius("groove:inner") - radius("pilot:register"), 3)
    minimum("shoulder_width_mm", radius(seat) - radius("passage:shaft_clearance"), 4)
    for i in range(6):
        hole = f"bolt_{i}:clearance"
        pocket = f"recess_{i}:head_clearance"
        floor = f"recess_{i}:head_seat"
        xy = center(hole)[:2]
        pitch = dist(origin, xy)
        prefix = f"bolt_{i}_"
        exact(prefix + "through_diameter_mm", 2 * radius(hole), 6.6)
        exact(prefix + "head_diameter_mm", 2 * radius(pocket), 11)
        exact(prefix + "recess_depth_mm", faces[pocket]["extent_mm"][2], 7)
        exact(prefix + "pcd_mm", 2 * pitch, p["pcd"])
        angle = atan2(xy[1] - origin[1], xy[0] - origin[0])
        exact(prefix + "angle_error_rad", remainder(angle - i * pi / 3, 2 * pi), 0)
        exact(
            prefix + "offset_mm",
            max(dist(xy, center(k)[:2]) for k in (pocket, floor)),
            0,
        )
        exact(prefix + "web_mm", z(floor) - z("flange:outer_contact"), 5)
        minimum(prefix + "rim_mm", radius("flange:rim") - pitch - radius(pocket), 5.5)
        minimum(
            prefix + "tool_gap_mm", pitch - radius(pocket) - radius("hub:outside"), 6
        )
        minimum(
            prefix + "seal_gap_mm", pitch - radius(hole) - radius("groove:outer"), 4
        )
    return report
