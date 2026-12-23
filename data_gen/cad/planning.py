"""Compile explicit engineering sentences into validated, geometry-independent gauges."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory

from ..program import number
from ..strict import key
from . import session

N = r"(-?(?:\d+(?:\.\d+)?|\.\d+))"
XYZ = rf"\(\s*{N}\s*,\s*{N}\s*,\s*{N}\s*\)"
SIZES = rf"{N}\s*[x×]\s*{N}\s*[x×]\s*{N}"


def translate(public, adapter):
    """Ask a separate offline planner to normalize each source clause, never to approve it."""
    from .invention import _planning_call

    session.validate_public(public)
    clauses = [
        c.strip() for c in re.split(r";|\n|\.(?=\s|$)", public["brief"]) if c.strip()
    ]
    if not 1 <= len(clauses) <= 32 or len(public["brief"]) > 4096:
        raise ValueError("excessive brief")
    request = {
        "brief": public["brief"],
        "parameters": public["parameters"],
        "spec": {"bounds": public["bounds"], "clauses": clauses},
        "instructions": (
            "As an inspection engineer normalize the supplied public clauses into explicit checks in mm. "
            'Return JSON {"clauses":[["sentence"],[]]} with one list per source clause, in order. '
            "Use an empty list for ambiguous, unsupported or partially translatable requirements. Never invent dimensions or tolerances. "
            "Use the following syntax, replacing all example numbers with specified values. "
            "Plate 30 x 20 x 6 mm; Through bore diameter $diameter mm along Z at (15,10) with center tolerance 0.02 mm and diameter tolerance 0.04 mm; "
            "Keep material box 4 x 3 x 1 mm at (0,0,0); Keep clearance box 1 x 2 x 3 mm at (1,1,1); "
            "Passage diameter 2 mm from (2,3,0) to (2,3,6); Minimum web 1 mm; Minimum section area 12 mm2 at X=5 mm; "
            "Mill from zmax to (2,3,1) with cutter radius 1 mm, stickout 6 mm, holder radius 2 mm, clearance 0.1 mm. "
            "Box coordinates are the lower corner. Bore diameter may also be literal. Output no CAD program."
        ),
    }
    reply = _planning_call(adapter, "measurements", request)
    session.fields(reply, ["clauses"])
    groups = reply["clauses"]
    if not isinstance(groups, list) or len(groups) != len(clauses):
        raise ValueError("missing source clause")
    sentences = []
    unresolved = []
    for source, group in zip(clauses, groups, strict=True):
        if (
            not isinstance(group, list)
            or len(group) > 8
            or any(
                not isinstance(s, str)
                or not s.strip()
                or re.search(r";|\n|\.(?=\s)", s)
                for s in group
            )
        ):
            raise ValueError("invalid normalized clause")
        if not group:
            unresolved.append(source)
        sentences.extend(group)
    result = plan({**public, "brief": "; ".join(sentences) or "No recognized clauses"})
    result["unresolved"].extend(unresolved)
    result.update(
        public_id=key(public),
        translation=[
            {"source": s, "measurements": g}
            for s, g in zip(clauses, groups, strict=True)
        ],
        status="incomplete" if result["unresolved"] else "requires_review",
    )
    return result


def plan(public):
    """Every clause must be accounted for. Never fill in a missing tolerance."""
    session.validate_public(public)
    bounds = public["bounds"]
    if len(public["brief"]) > 4096:
        raise ValueError("oversized brief")
    clauses = [
        s.strip() for s in re.split(r";|\n|\.(?=\s|$)", public["brief"]) if s.strip()
    ]
    regions = []
    bores = []
    access = []
    sections = []
    missing = []
    checks = {"regions": regions}
    for i, clause in enumerate(clauses):
        text = " ".join(clause.lower().split())
        name = f"feature{i}"
        if m := re.fullmatch(rf"(?:a )?(?:plate|block|envelope) {SIZES} mm", text):
            if any(
                abs((bounds[j + 3] - bounds[j]) - float(value)) > 1e-7
                for j, value in enumerate(m.groups())
            ):
                raise ValueError("contradictory envelope")
        elif m := re.fullmatch(
            rf"(?:a )?through (?:bore|hole) (?:diameter |ø)({N[1:-1]}|\$[a-z][a-z0-9_]*) mm (?:along|on) ([xyz]) at \(\s*{N}\s*,\s*{N}\s*\) (?:with )?center tolerance {N} mm (?:and )?diameter tolerance {N} mm",
            text,
        ):
            dia, axis, u, v, ct, dt = m.groups()
            j = "xyz".index(axis)
            start = [float(u), float(v)]
            start.insert(j, bounds[j])
            radius = f"={dia[1:]}/2" if dia.startswith("$") else float(dia) / 2
            shape = [axis, *start, bounds[j + 3] - bounds[j], radius]
            bores.append(
                {
                    "id": name,
                    "shape": shape,
                    "center_tolerance_mm": float(ct),
                    "diameter_tolerance_mm": float(dt),
                }
            )
            # The guaranteed clear core must allow both position and diameter tolerance.
            shrink = float(ct) + float(dt) / 2
            if isinstance(radius, str):
                if dia[1:] not in public["parameters"]:
                    raise ValueError("unknown bore parameter")
                core = radius + "-" + format(shrink, ".15f")
            else:
                core = radius - shrink
            regions.append({"id": name, "expect": "void", "shape": [*shape[:-1], core]})
        elif m := re.fullmatch(
            rf"(?:keep )?(?:a )?(?:clear )?passage (?:diameter |ø){N} mm from {XYZ} to {XYZ}",
            text,
        ):
            diameter, *coords = map(float, m.groups())
            a, b = coords[:3], coords[3:]
            radius = diameter / 2
            vector = [y - x for x, y in zip(a, b, strict=True)]
            if sum(d != 0 for d in vector) != 1:
                raise ValueError("expected one axial passage")
            j = next(k for k, d in enumerate(vector) if d)
            a[j] = min(a[j], b[j])
            if (
                a[j] < bounds[j]
                or a[j] + abs(vector[j]) > bounds[j + 3]
                or any(
                    a[k] - radius < bounds[k] or a[k] + radius > bounds[k + 3]
                    for k in range(3)
                    if k != j
                )
            ):
                raise ValueError("passage outside part envelope")
            regions.append(
                {
                    "id": name,
                    "expect": "void",
                    "shape": ["xyz"[j], *a, abs(vector[j]), radius],
                }
            )
        elif m := re.fullmatch(
            rf"(?:keep |require )?(material|clearance|void) (?:box )?{SIZES} mm (?:at|from) {XYZ}",
            text,
        ):
            kind, *dims = m.groups()
            size = list(map(float, dims[:3]))
            point = list(map(float, dims[3:]))
            if any(
                point[j] < bounds[j] or point[j] + size[j] > bounds[j + 3]
                for j in range(3)
            ):
                raise ValueError("box outside envelope")
            regions.append(
                {
                    "id": name,
                    "expect": "material" if kind == "material" else "void",
                    "shape": ["box", *point, *size],
                }
            )
        elif m := re.fullmatch(
            rf"minimum (?:wall|web)(?: thickness)? (?:of )?{N} mm", text
        ):
            if "minimum_web_mm" in checks:
                raise ValueError("ambiguous minimum web")
            checks["minimum_web_mm"] = number(float(m[1]))
        elif m := re.fullmatch(
            rf"minimum section area {N} mm(?:2|²) at ([xyz])\s*=\s*{N} mm", text
        ):
            minimum, axis, position = m.groups()
            j = "xyz".index(axis)
            if not bounds[j] < float(position) < bounds[j + 3]:
                raise ValueError("section must be inside envelope")
            center = [(bounds[k] + bounds[k + 3]) / 2 for k in range(3)]
            center[j] = float(position)
            sections.append(
                {
                    "id": name,
                    "shape": [
                        "minimum_area",
                        *center,
                        *(int(k == j) for k in range(3)),
                        float(minimum),
                    ],
                }
            )
        elif m := re.fullmatch(
            rf"mill from ([xyz](?:min|max)) to {XYZ} with cutter radius {N} mm, stickout {N} mm, holder radius {N} mm, clearance {N} mm",
            text,
        ):
            side, *dims = m.groups()
            x, y, z, r, stick, holder, pad = map(float, dims)
            access.append(
                {
                    "id": name,
                    "from": [side],
                    "tip_mm": [x, y, z],
                    "cutter_radius_mm": r,
                    "stickout_mm": stick,
                    "holder_radius_mm": holder,
                    "holder_clearance_mm": pad,
                }
            )
        else:
            missing.append(clause)
    if bores:
        checks["through_bores"] = bores
    if access:
        checks["billet_milling"] = {"access": access}
    if sections:
        checks["required_sections"] = sections
    if not regions:
        missing.append("No measurable material or void region")
    if not any(r["expect"] == "material" for r in regions):
        missing.append("No material retention requirement")
    if not any(r["expect"] == "void" for r in regions):
        missing.append("No clearance requirement")
    if len(regions) > 16:
        raise ValueError("too many preview regions")
    task = {"schema": "data-gen/task/1", "public": public, "private": checks}
    if regions:
        grid, spec = session.validate(task)
        for name in public["parameters"]:
            if len(public["parameters"][name]) > 1 and not any(
                b["shape"][-1] == f"={name}/2" for b in bores
            ):
                missing.append(f"Unmeasured parameter {name}")
        for values in grid:
            session._inspection(spec, values, bounds, preview=True)
    return {
        "status": "incomplete" if missing else "planned",
        "unresolved": missing,
        "checks": checks,
        "public_id": key(public),
        "manufacturing_qualified": False,
    }


def assess(public, program):
    result = plan(public)
    if result["unresolved"]:
        return result
    task = {"schema": "data-gen/task/1", "public": public, "private": result["checks"]}
    grid, _ = session.validate(task)
    rows = []
    for values in grid:
        with TemporaryDirectory() as tmp:
            observed = session.measure(
                program, public["bounds"], values, root=Path(tmp), **task["private"]
            )
        checks = observed.get("checks") or {}
        rows.append(
            {
                "values": values,
                "status": observed["status"],
                "checks": checks,
                "attention": [k for k, v in checks.items() if v["status"] != "pass"],
            }
        )
    states = {r["status"] for r in rows}
    result.update(
        settings=rows,
        program_id=key(program),
        status="sampled"
        if states == {"pass"}
        else "fail"
        if "fail" in states
        else "unverified",
    )
    return result
