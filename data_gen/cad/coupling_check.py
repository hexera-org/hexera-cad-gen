"""Post-export checks, independent of feature IDs and OCC tag order."""

import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..strict import key, loads
from . import attachment, coupling, critic, face_drive, fit


def require(ok, label):
    if not ok:
        raise ValueError(label)


def check_faces(d, faces):
    """Recover sizing inputs from cylinder normals, axes, diameters and trim areas."""
    remaining = {k: list(v) for k, v in faces.items()}
    z = d["height"] - d["end"]
    x = d["hub"] / 2 + d["wire"] / 2 + d.get("keeper_gap", 0.5)
    y = d["pin"] / 2 + 2 * d["wire"] + 0.6

    def match(name, axis, inner, center, dia, count=1, length=None):
        rows = [
            r
            for r in remaining[name]
            if r["axis"] == axis
            and r["inner"] is inner
            and math.dist(r["center"], center) < 1e-5
            and abs(r["diameter"] - dia) < 1e-5
        ]
        require(len(rows) == count, "missing or extra cylindrical interface")
        for row in rows:
            require(
                math.isfinite(row["area"]) and row["area"] > 0, "invalid interface area"
            )
            if length is not None:
                require(
                    abs(row["area"] - math.pi * dia * length) < 1e-4, "short interface"
                )
            remaining[name].remove(row)
        return rows[0]["diameter"]

    shaft = match("shaft", "z", False, [0, 0], d["shaft"])
    bore = match("hub", "z", True, [0, 0], d["shaft"] + 2 * d["radial"])
    outside = match("hub", "z", False, [0, 0], d["hub"])
    match("hub", "z", False, [0, 0], d["flange"], length=d["thick"])
    for j in range(d["holes"]):
        a = math.radians(d.get("phase", 0)) + j * math.tau / d["holes"]
        center = [d["pcd"] / 2 * f(a) for f in (math.cos, math.sin)]
        match("hub", "z", True, center, 4.5, length=d["thick"])
    if d.get("face_drive"):
        for xy in face_drive.centers(
            d["pcd"], d["holes"], d["phase"], shift=d.get("lug_inset", 1.5)
        ):
            match(
                "hub",
                "z",
                False,
                xy,
                2 * d.get("lug_radius", 4),
                length=d.get("lug_height", 3),
            )
    pin = match("pin", "x", False, [0, z], d["pin"])
    match("pin", "x", False, [0, z], d["head"], length=d["cap"])
    cross = [
        match(k, "x", True, [0, z], d["pin"] + 2 * d["drill"], count=n)
        for k, n in [("hub", 2), ("shaft", 1)]
    ]
    hole = match("pin", "y", True, [x, z], d["wire"] + 0.2)
    wire = match(
        "keeper", "y", False, [x, z], d["wire"], length=2 * (y - 1.5 * d["wire"])
    )
    for side in (-1, 1):
        match(
            "keeper",
            "z",
            False,
            [x, side * y],
            d["wire"],
            length=d["pin"] - 1.5 * d["wire"],
        )
    require(not any(remaining.values()), "unexpected interface")
    return {
        "shaft_radial_mm": (bore - shaft) / 2,
        "cross_radial_mm": [(v - pin) / 2 for v in cross],
        "wire_radial_mm": (hole - wire) / 2,
        "barrel_wall_mm": (outside - bore) / 2,
    }


def verify(raw, request):
    require(raw["request_id"] == key(request), "unbound coupling evidence")
    measured = check_faces(request["dims"], raw["cylinders"])
    paths = raw["corridors"]
    targets = {
        "shaft": {"hub"},
        "pin": {"hub", "shaft"},
        "straight_wire": {"pin", "shaft", "hub"},
    }
    require(paths.keys() == targets.keys(), "incomplete assembly sequence")
    for k, names in targets.items():
        require(
            paths[k].keys() == names
            and all(fit.verdict(row, 0) == "clear" for row in paths[k].values()),
            "blocked insertion",
        )
    controls = raw["controls_mm3"]
    require(set(controls) == {"-1", "1"}, "missing reversal")
    minimum = request["controls"]["minimum_intersection_mm3"]
    failures = []
    for sign, group in controls.items():
        expected = {
            "shaft_twist",
            "hub_twist",
            "shaft_pull",
            "hub_pull",
            "unlocked_twist",
            "unlocked_pull",
            "wire_escape",
            "head" if sign == "1" else "keeper",
        }
        require(group.keys() == expected, "missing control")
        for name, value in group.items():
            require(
                type(value) in (int, float) and math.isfinite(value) and value >= 0,
                "invalid control volume",
            )
            if not (value == 0 if name.startswith("unlocked") else value >= minimum):
                failures.append(name + ":" + sign)
    return measured, sorted(failures)


def audit(
    folder,
    product_id,
    answer,
    load,
    change,
    controls,
    *,
    phase=None,
    lugs=False,
    relieved=False,
    profile=None,
    keeper_gap=0.5,
):
    screen = coupling.screen(answer, load, change)
    shaft, _, _, pcd = load
    dims = {**answer, "shaft": shaft, "pcd": pcd, "height": answer["height"] + change}
    recipe = coupling.recipe(answer, shaft, pcd, keeper_gap=keeper_gap)
    if keeper_gap != 0.5:
        dims["keeper_gap"] = keeper_gap
    if phase is not None:
        from .flange_joint import rotate_pattern

        rotate_pattern(recipe, "hub", phase)
        dims["phase"] = phase
    if lugs:
        face_drive.features(recipe, "hub", relieved=relieved, profile=profile)
        if relieved:
            dims["lug_inset"] = face_drive.inset(pcd, True)
        if profile:
            dims.update(
                lug_radius=profile.radius,
                lug_height=profile.height,
                lug_inset=profile.shift,
            )
        dims["face_drive"] = True
    report = loads(critic._artifact(folder, "product.json"))
    require(
        key(report) == product_id
        and key(recipe)
        == report["recipe_id"]
        == key(loads(critic._artifact(folder, "recipe.json")))
        and report["overrides"] == ({"height": dims["height"]} if change else {}),
        "wrong product or setting",
    )
    rows = report["members"]
    require(
        set(rows) == {"shaft", "pin", "hub", "keeper"}
        and len(report["assembly"]["pairs"]) == 6,
        "incomplete assembly",
    )
    for name, row in rows.items():
        step = critic._artifact(folder, name + "/model.step")
        require(attachment.digest(step) == row["step_sha256"], "changed part")
        facts = attachment.extract(step)[1]["measured_step"]
        require(
            row["volume_mm3"] == facts["volume_mm3"]
            and row["bounds"] == facts["bounds"],
            "changed mass",
        )
    assembly = critic._artifact(folder, "assembly.step")
    require(
        attachment.digest(assembly) == report["assembly"]["assembly_sha256"],
        "changed assembly",
    )
    request = {
        "sha256": attachment.digest(assembly),
        "volumes": {k: v["volume_mm3"] for k, v in rows.items()},
        "dims": dims,
        "controls": controls,
    }
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "assembly.step").write_bytes(assembly)
        subprocess.run(
            kernel(work, "cad.coupling_worker", attachment.encode(request).decode()),
            env=ENV,
            timeout=60,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        raw = loads(critic._artifact(work, "audit.json"))
    measured, failures = verify(raw, request)
    mass = {
        k: v["volume_mm3"] * (0.0027 if k == "hub" else 0.0078) for k, v in rows.items()
    }
    return {
        "screen": screen,
        "interfaces": measured,
        "audit": raw,
        "mass_g": mass,
        "total_g": math.fsum(mass.values()),
        "failures": screen["failures"] + failures,
        "manufacturing_qualified": False,
    }
