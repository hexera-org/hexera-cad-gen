"""Cross-check portable CAD graph references without loading a CAD kernel."""

from collections import Counter
from itertools import product
from math import dist, fsum, isclose, isfinite, pi, prod, radians, sin

from ..strict import key


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _index(i, size):
    _check(type(i) is int and 0 <= i < size, "invalid graph reference")
    return i


def _numeric(value):
    return type(value) in (int, float) and isfinite(value)


def _vector(values, size):
    _check(
        isinstance(values, list) and len(values) == size and all(map(_numeric, values)),
        "invalid measurement vector",
    )


def _closed(wire, edges):
    # A seam can occur twice and a circle may start and finish at one vertex.
    # Even degree alone is insufficient: two disjoint rings aren't one wire.
    for start in edges[wire[0]]["vertices"]:
        current = start
        for index in wire:
            a, b = edges[index]["vertices"]
            if current not in (a, b):
                break
            current = b if current == a else a
        else:
            if current == start:
                return True
    return False


def topology(record):
    graph = record["brep"]
    facts = record["measured_step"]
    vertices, edges, faces = (graph[k] for k in ("vertices_mm", "edges", "faces"))
    _check(
        all(isinstance(items, list) for items in (vertices, edges, faces))
        and len(vertices) + len(edges) + len(faces) <= 10000,
        "invalid graph size",
    )
    for point in vertices:
        _vector(point, 3)
    referenced = set()
    routed = any(op["shape"][0] == "sweep" for op in record["operations"])
    rational = (
        len(record["operations"]) == 1
        and record["operations"][0]["shape"][0] == "nurbs"
    )
    cubic = any(
        "bezier" in op or op["shape"][0] == "skin" for op in record["operations"]
    )
    controls = []
    curved = routed or any(
        op["shape"][0] in ("arcprofile", "arcprofile3d") for op in record["operations"]
    )
    for edge in edges:
        _check(
            isinstance(edge["vertices"], list)
            and len(edge["vertices"]) == 2
            and _numeric(edge["length_mm"])
            and edge["length_mm"] >= 0,
            "invalid edge",
        )
        referenced.update(_index(v, len(vertices)) for v in edge["vertices"])
        _check(
            ("nurbs_samples" in edge) == rational, "missing or unexpected NURBS support"
        )
        _check(
            ("cubic_controls_mm" in edge) == (cubic and edge["curve"] == "BSpline"),
            "missing or unexpected spline support",
        )
        if "cubic_controls_mm" in edge:
            points = edge["cubic_controls_mm"]
            controls.append(points)
            if points is not None:
                _check(
                    isinstance(points, list) and len(points) == 4,
                    "invalid cubic support",
                )
                for point in points:
                    _vector(point, 3)
                a, b = [vertices[j] for j in edge["vertices"]]
                _check(
                    any(
                        max(dist(a, row[0]), dist(b, row[-1])) <= 1e-6
                        for row in (points, points[::-1])
                    ),
                    "invalid cubic endpoints",
                )
        _check(
            ("circle" in edge) == (curved and edge["curve"] == "Circle"),
            "missing or unexpected circular support",
        )
        if "circle" in edge:
            info = edge["circle"]
            center, axis, mid = info["center_mm"], info["axis"], info["midpoint_mm"]
            for vector in (center, axis, mid):
                _vector(vector, 3)
            r, angle = info["radius_mm"], info["sweep_deg"]
            _check(
                _numeric(r)
                and r > 0
                and _numeric(angle)
                and 0 < angle <= 360.00001
                and isclose(
                    edge["length_mm"], r * radians(angle), rel_tol=1e-8, abs_tol=1e-8
                )
                and isclose(fsum(x * x for x in axis), 1, abs_tol=1e-7),
                "invalid circular dimensions",
            )
            ends = [vertices[j] for j in edge["vertices"]]
            for p in [mid, *ends]:
                _check(
                    isclose(dist(center, p), r, abs_tol=1e-6)
                    and abs(
                        fsum(
                            (x - y) * z for x, y, z in zip(p, center, axis, strict=True)
                        )
                    )
                    < 1e-6,
                    "invalid circular support",
                )
            for p in ends:
                _check(
                    isclose(
                        dist(mid, p), 2 * r * sin(radians(angle) / 4), abs_tol=1e-6
                    ),
                    "invalid circular trim",
                )
        _check(
            isinstance(edge["face_uses"], list) and len(edge["face_uses"]) == 2,
            "invalid incidence",
        )
        for face in edge["face_uses"]:
            _index(face, len(faces))
    _check(len(referenced) == len(vertices), "orphan vertex")
    if rational:
        from .. import nurbs

        nurbs.verify_graph(record["operations"][0]["shape"], vertices, edges)
    if cubic and len(record["operations"]) == 1:
        from . import cubics

        shape = record["operations"][0]["shape"]
        if shape[0] == "skin":
            from .. import skin

            skin.verify_graph(shape, vertices, edges)
        else:
            _cubic_correspondence(cubics.targets(shape), controls)

    uses = [[] for _ in edges]
    supported = 0
    for i, face in enumerate(faces):
        _check(_numeric(face["area_mm2"]) and face["area_mm2"] > 0, "invalid face area")
        _vector(face["centroid_mm"], 3)
        _vector(face["occ_bounds_mm"], 6)
        _check(isinstance(face["loops"], list) and face["loops"], "missing wires")
        for wire in face["loops"]:
            _check(isinstance(wire, list) and wire, "empty wire")
            for edge in wire:
                _index(edge, len(edges))
                uses[edge].append(i)
            _check(_closed(wire, edges), "open or disconnected wire")
        support = face["sampled_support"]
        samples = _index(support["samples"], 6)
        if samples:
            _vector(face["sample_mm"], 3)
            _vector(face["normal"], 3)
            _check(
                isclose(fsum(x * x for x in face["normal"]), 1, abs_tol=1e-6),
                "invalid face normal",
            )
        _check(
            ("torus" in face) == (routed and face["surface"] == "Torus"),
            "missing or unexpected bend surface",
        )
        if "torus" in face:
            ring = face["torus"]
            _vector(ring["center_mm"], 3)
            _vector(ring["axis"], 3)
            _check(
                isclose(fsum(x * x for x in ring["axis"]), 1, abs_tol=1e-6)
                and _numeric(ring["major_mm"])
                and _numeric(ring["minor_mm"])
                and ring["major_mm"] > ring["minor_mm"] > 0
                and type(ring["inward"]) is bool,
                "invalid torus",
            )
            if samples:
                offset = [
                    x - y
                    for x, y in zip(face["sample_mm"], ring["center_mm"], strict=True)
                ]
                projection = fsum(
                    x * y for x, y in zip(offset, ring["axis"], strict=True)
                )
                arm = [
                    x - projection * y
                    for x, y in zip(offset, ring["axis"], strict=True)
                ]
                scale = ring["major_mm"] / dist(arm, [0, 0, 0])
                minor = [x - scale * y for x, y in zip(offset, arm, strict=True)]
                sign = -1 if ring["inward"] else 1
                _check(
                    dist(minor, [sign * ring["minor_mm"] * x for x in face["normal"]])
                    < 1e-5,
                    "inconsistent torus sample",
                )
        if face["surface"] == "Cylinder":
            cylinder = face["cylinder"]
            _vector(cylinder["axis"], 3)
            _vector(cylinder["axis_point_mm"], 3)
            _check(
                isclose(fsum(x * x for x in cylinder["axis"]), 1, abs_tol=1e-6)
                and _numeric(cylinder["diameter_mm"])
                and cylinder["diameter_mm"] > 0
                and type(cylinder["inward"]) is bool,
                "invalid cylinder",
            )
        candidates = support["candidates"]
        _check(isinstance(candidates, list), "invalid support")
        seen = set()
        for candidate in candidates:
            op = _index(candidate["operation_index"], len(record["operations"]))
            _check(
                op not in seen and _index(candidate["hits"], samples + 1) > 0,
                "invalid sampled attribution",
            )
            seen.add(op)
        supported += bool(candidates)
    euler = len(vertices) - len(edges) + sum(2 - len(f["loops"]) for f in faces)
    _check(
        all(
            sorted(edge["face_uses"]) == used
            for edge, used in zip(edges, uses, strict=True)
        ),
        "inconsistent edge incidence",
    )
    _check(
        euler == facts["boundary_euler"]
        and supported == graph["faces_with_support"]
        and Counter(f["surface"] for f in faces) == graph["surface_counts"]
        and Counter(e["curve"] for e in edges) == graph["curve_counts"]
        and isclose(
            fsum(f["area_mm2"] for f in faces), facts["area_mm2"], rel_tol=1e-9
        ),
        "inconsistent graph measurements",
    )


def _cubic_correspondence(targets, controls):
    from . import cubics

    _check(
        len(controls) == len(targets)
        and all(
            sum(cubics.matches(target, row) for row in controls) == 1
            for target in targets
        ),
        "invalid cubic correspondence",
    )


def tool_properties(record):
    """Check dimensions and graph bindings without executing CAD or expressions."""
    ops = record["operations"]
    for feature, node in zip(
        record["source"]["program"], record["construction_graph"], strict=True
    ):
        routed = feature["shape"][0] == "sweep"
        shelled = feature["op"] == "shell"
        _check(shelled == ("shells" in node), "unexpected or missing shell evidence")
        if shelled:
            _check(
                node["operations"] == [1] and node is record["construction_graph"][1],
                "misplaced shell",
            )
            _shells(record, node["shells"], feature)
        for idx in node["operations"]:
            op = ops[_index(idx, len(ops))]
            if (
                feature["shape"][0] in ("bezier", "bezier3d", "bezierturn")
                or "bezier" in op
                or op["shape"][0] in ("bezier", "bezier3d", "bezierturn")
            ):
                from .. import bezier

                _check(
                    feature["shape"][0] == op["shape"][0]
                    and op["shape"][0] in bezier.KINDS
                    and key(op["bezier"]) == key(bezier.properties(op["shape"])),
                    "invalid bezier properties",
                )
            _check(
                shelled == (op["op"] == "shell") == ("shell" in op),
                "invalid shell operation",
            )
            lofted = feature["shape"][0] in ("loft", "skin", "nurbs")
            _check(
                lofted
                == (op["shape"][0] in ("loft", "skin", "nurbs"))
                == ("loft" in op),
                "missing or unexpected loft",
            )
            if lofted:
                from .. import loft

                _check(
                    feature["shape"][0] == op["shape"][0]
                    and key(op["loft"]) == key(loft.properties(op["shape"])),
                    "invalid loft dimensions",
                )
            _check(
                routed == (op["shape"][0] == "sweep") == ("sweep" in op),
                "missing or unexpected sweep",
            )
            if routed:
                from ..sweep import properties

                _check(
                    key(op["sweep"]) == key(properties(op["shape"])),
                    "invalid sweep dimensions",
                )


def _shells(record, rows, feature):
    from . import shell

    ops = record["operations"]
    _check(
        isinstance(rows, list) and len(rows) == len(record["tested_settings"]),
        "incomplete shell settings",
    )
    roles = feature["shape"][2:]
    _check(
        feature["shape"][0] == "walls"
        and record["source"]["program"][0]["op"] == "add"
        and ops[0]["op"] == "add",
        "invalid shell source",
    )
    kinds = [f["kind"] for f in ops[1]["shell"]["outer"]]
    for i, row in enumerate(rows):
        stock = row["stock"]
        _check(
            type(row["setting_index"]) is int
            and row["setting_index"] == i
            and isinstance(stock, list)
            and 5 <= len(stock) <= 86
            and stock[0] == ops[0]["shape"][0]
            and all(_numeric(v) and abs(v) <= 10000 for v in stock[1:])
            and key(row["open_roles"]) == key(roles),
            "invalid shell setting",
        )
        selector = ["walls", row["thickness_mm"], *roles]
        data = shell.plan(stock, selector)
        _check([f["kind"] for f in data["outer"]] == kinds, "unstable shell role count")
        check = row["verification"]
        digest = check["step_sha256"]
        _check(
            isinstance(digest, str)
            and len(digest) == 64
            and all(c in "0123456789abcdef" for c in digest)
            and key(row["removed_mm3"]) == key(data["removed_mm3"]),
            "invalid shell measurements",
        )
        if not i:
            _check(
                key(stock) == key(ops[0]["shape"])
                and key(selector) == key(ops[1]["shape"])
                and key(data) == key(ops[1]["shell"])
                and (len(ops) != 2 or digest == record["geometry_step_sha256"]),
                "invalid nominal shell",
            )
        shell.validate_report(data, check)


def finishes(record):
    """Check selection records without loading the CAD runtime or running source."""
    source = record["source"]["program"]
    nodes = record["construction_graph"]
    ops = record["operations"]
    kinds = ("fillet", "chamfer", "inner_fillet")
    count = sum(feature["op"] in kinds for feature in source)
    _check(count <= 8 and count < len(source), "invalid finish count")
    settings = record["tested_settings"]
    totals = [0] * len(settings)
    offsets = [0] * len(settings)
    for i, (feature, node) in enumerate(zip(source, nodes, strict=True)):
        finished = feature["op"] in kinds
        _check(
            finished == ("finishes" in node), "missing or unexpected finish evidence"
        )
        if not finished:
            if count:
                for j, setting in enumerate(settings):
                    repeat = feature.get("repeat", 1)
                    if isinstance(repeat, str) and repeat.startswith("$"):
                        repeat = setting["values"][repeat[1:]]
                    _check(
                        type(repeat) is int and 1 <= repeat <= 64 - offsets[j] - count,
                        "invalid finish prefix",
                    )
                    offsets[j] += repeat
            continue
        index = len(ops) - len(source) + i
        _check(
            i >= len(source) - count
            and i > 0
            and index == offsets[0]
            and node["operations"] == [index]
            and ops[index]["op"] == feature["op"]
            and ops[index]["id"] == feature["id"]
            and set(feature) == {"op", "id", "shape"},
            "invalid finish operation",
        )
        rows = node["finishes"]
        _check(
            isinstance(rows, list) and len(rows) == len(record["tested_settings"]),
            "incomplete finish settings",
        )
        for j, row in enumerate(rows):
            shape = row["selector"]
            rails = row["selected_edges"]
            check = row["verification"]
            inner = feature["op"] == "inner_fillet"
            amount = "added_mm3" if inner else "removed_mm3"
            if count > 1:
                _check(
                    type(check["operation_index"]) is int
                    and check["operation_index"] == offsets[j]
                    and isinstance(check["step_sha256"], str)
                    and len(check["step_sha256"]) == 64
                    and all(c in "0123456789abcdef" for c in check["step_sha256"])
                    and (
                        j != 0
                        or i != len(source) - 1
                        or check["step_sha256"] == record["geometry_step_sha256"]
                    )
                    and check["feature"] == feature["id"],
                    "misbound finish evidence",
                )
            offsets[j] += 1
            _check(
                type(row["setting_index"]) is int
                and row["setting_index"] == j
                and isinstance(shape, list)
                and len(shape) in (6, 10)
                and shape[0] == "edges"
                and all(map(_numeric, shape[1:]))
                and shape[1] >= 0.001
                and isinstance(rails, list)
                and type(shape[5]) is int
                and 1 <= shape[5] == len(rails) <= 16,
                "invalid finish selector",
            )
            totals[j] += len(rails)
            _check(totals[j] <= 16, "finish rail budget")
            if not j:
                _check(
                    key(shape) == key(ops[index]["shape"])
                    and key(rails) == key(ops[index]["selected_edges"]),
                    "finish trace mismatch",
                )
            for rail in rails:
                if count > 1 or inner:
                    rank = rail["peer_rank"]
                    _check(
                        isinstance(rank, list)
                        and len(rank) == 7
                        and all(type(n) is int and 0 <= n <= 4096 for n in rank)
                        and all(rank[k] + rank[k + 3] < rank[0] for k in (1, 2, 3)),
                        "invalid peer rank",
                    )
                _check(
                    rail.get("concave", False) is inner, "finish orientation mismatch"
                )
                for field in (
                    "start_mm",
                    "end_mm",
                    "midpoint_mm",
                    "inward_u",
                    "inward_v",
                ):
                    _vector(rail[field], 3)
                p, q = rail["start_mm"], rail["end_mm"]
                a, b = rail["inward_u"], rail["inward_v"]
                cross = [
                    a[1] * b[2] - a[2] * b[1],
                    a[2] * b[0] - a[0] * b[2],
                    a[0] * b[1] - a[1] * b[0],
                ]
                _check(
                    _numeric(rail["length_mm"])
                    and rail["length_mm"] > 0
                    and all(
                        isclose(fsum(x * x for x in axis), 1, abs_tol=1e-7)
                        for axis in (a, b)
                    )
                    and abs(fsum(x * y for x, y in zip(a, b, strict=True))) < 1e-7
                    and dist(
                        [
                            x + rail["length_mm"] * d
                            for x, d in zip(p, cross, strict=True)
                        ],
                        q,
                    )
                    < 1e-6,
                    "invalid finish frame",
                )
                _check(
                    isclose(dist(p, q), rail["length_mm"], abs_tol=1e-8)
                    and dist(
                        rail["midpoint_mm"],
                        [(a + b) / 2 for a, b in zip(p, q, strict=True)],
                    )
                    < 1e-8,
                    "invalid finish endpoints",
                )
            factor = 0.5 if feature["op"] == "chamfer" else 1 - pi / 4
            expected = factor * shape[1] ** 2 * fsum(r["length_mm"] for r in rails)
            opposite = "removed_mm3" if inner else "added_mm3"
            _check(
                check["status"] == "pass"
                and opposite not in check
                and "expected_" + opposite not in check
                and type(check["matched_faces"]) is int
                and check["matched_faces"] == len(rails)
                and check["excess_mm3"] == check["missing_mm3"] == 0
                and all(
                    _numeric(check[k])
                    and check[k] > 0
                    and isclose(check[k], expected, rel_tol=1e-7, abs_tol=1e-7)
                    for k in (amount, "expected_" + amount)
                ),
                "invalid finish measurements",
            )
            if not j:
                _check(
                    isclose(
                        ops[index]["delta_mm3"],
                        expected if inner else -expected,
                        rel_tol=1e-7,
                        abs_tol=1e-7,
                    ),
                    "finish volume mismatch",
                )


def sketch_solutions(record):
    settings = record["tested_settings"]
    nodes = record["construction_graph"]
    program = record["source"]["program"]
    if not any(
        "constraints" in feature or "solutions" in node
        for feature, node in zip(program, nodes, strict=True)
    ):
        return
    offsets = [0] * len(settings)
    for i, (feature, node) in enumerate(zip(program, nodes, strict=True)):
        constrained = "constraints" in feature
        _check(constrained == ("solutions" in node), "missing or unexpected solutions")
        if constrained:
            _check(isinstance(node["solutions"], list), "invalid solution list")
            shape = feature["shape"]
            _check(
                isinstance(shape, list)
                and shape
                and shape[0]
                in (
                    "profile",
                    "profile3d",
                    "revolve",
                    "arcprofile",
                    "arcprofile3d",
                    "bezier",
                    "bezier3d",
                    "bezierturn",
                ),
                "invalid constrained source",
            )
            pos = 11 if shape[0] in ("profile3d", "arcprofile3d", "bezier3d") else 5
            stride = (
                3
                if shape[0]
                in ("arcprofile", "arcprofile3d", "bezier", "bezier3d", "bezierturn")
                else 2
            )
            vertices = 0
            while pos < len(shape):
                n = shape[pos]
                _check(type(n) is int and 3 <= n <= 24, "invalid sketch counts")
                vertices += n
                pos += 1 + stride * n
            _check(
                pos == len(shape) and 3 <= vertices <= 24, "invalid sketch vertex count"
            )
            rules = feature["constraints"]
            _check(
                isinstance(rules, list)
                and 1 <= len(rules) <= 64
                and all(isinstance(r, list) and r for r in rules),
                "invalid constraint list",
            )
            equations = sum(
                2 if r[0] in ("at", "midpoint", "mirror_u", "mirror_v") else 1
                for r in rules
            )
            _check(equations == 2 * vertices, "sketch equation count mismatch")
        solutions = iter(node.get("solutions", []))
        for j, row in enumerate(settings):
            count = feature.get("repeat", 1)
            if isinstance(count, str) and count.startswith("$"):
                count = row["values"][count[1:]]
            _check(
                type(count) is int and 1 <= count <= 64 - offsets[j],
                "invalid solution expansion",
            )
            if constrained:
                for op in range(offsets[j], offsets[j] + count):
                    s = next(solutions, None)
                    _check(
                        isinstance(s, dict)
                        and all(
                            type(s[k]) is int
                            for k in (
                                "setting_index",
                                "source_index",
                                "operation_index",
                                "rank",
                                "equations",
                                "degrees_of_freedom",
                                "redundant_equations",
                                "iterations",
                            )
                        )
                        and s["setting_index"] == j
                        and s["source_index"] == i
                        and s["operation_index"] == op
                        and s["rank"] == s["equations"] == equations
                        and s["degrees_of_freedom"] == s["redundant_equations"] == 0
                        and _numeric(s["condition_number"])
                        and 1 <= s["condition_number"] <= 10000
                        and _numeric(s["max_residual_mm"])
                        and 0 <= s["max_residual_mm"] <= 2e-9
                        and 0 <= s["iterations"] <= 32,
                        "invalid solver evidence",
                    )
            offsets[j] += count
        _check(not list(solutions), "extra solver evidence")


def _settings(record):
    source = record["source"]
    values = source["values"]
    recipe = source["recipe"]
    _check(
        isinstance(values, dict)
        and len(values) <= 6
        and all(map(_numeric, values.values())),
        "invalid nominal settings",
    )
    if recipe == "data-gen/cad/1":
        # Read only the embedded declarations. The former generators are
        # deliberately absent; this cannot certify their original ranges.
        ranges = source["ranges"]
        _check(
            source["construction"] == "catalog_recipe"
            and isinstance(ranges, dict)
            and ranges.keys() == values.keys(),
            "invalid legacy ranges",
        )
        for name, limits in ranges.items():
            _vector(limits, 3)
            lo, default, hi = limits
            _check(
                lo <= default <= hi and lo <= values[name] <= hi,
                "invalid legacy setting",
            )
        return [
            values,
            *(
                {**values, name: value}
                for name, (lo, _, hi) in ranges.items()
                for value in (lo, hi)
                if value != values[name]
            ),
        ]
    if recipe == "data-gen/carrier/1":
        _check(
            source["construction"] == "coordinated_carrier"
            and record["family"] == "bearing_carrier"
            and record["role"] in ("shaft", "bearing", "cover", "housing")
            and values.keys() == {"od_mm"}
            and type(values["od_mm"]) is int
            and 28 <= values["od_mm"] <= 34
            and source["ranges"] == {"od_mm": [28, 34, 34]},
            "invalid assembly source",
        )
        return [values]
    axes = source["axes"]
    kinds = {
        "data-gen/features/2": "session",
        "data-gen/program/1": "bounded_feature_program",
    }
    _check(
        recipe in kinds
        and source["construction"] == kinds[recipe]
        and isinstance(axes, dict)
        and axes.keys() == values.keys(),
        "invalid parametric recipe",
    )
    for name, axis in axes.items():
        _check(
            isinstance(axis, list)
            and 1 <= len(axis) <= 8
            and all(_numeric(v) and abs(v) <= 10000 for v in axis)
            and len(set(axis)) == len(axis)
            and key(axis[0]) == key(values[name]),
            "invalid parameter axis",
        )
    _check(prod(map(len, axes.values())) <= 64, "oversized parameter grid")
    return [dict(zip(axes, point, strict=True)) for point in product(*axes.values())]


def coverage(record):
    if record["source"]["recipe"] != "data-gen/carrier/1":
        _check(record["role"] == "model", "wrong component role")
    rows = record["tested_settings"]
    _check(isinstance(rows, list) and 1 <= len(rows) <= 64, "invalid setting count")
    expected = _settings(record)
    _check(
        len(rows) == len(expected)
        and {key(r["values"]) for r in rows} == set(map(key, expected)),
        "incomplete or duplicate settings",
    )
    extended = "inertia_mm5" in rows[0]
    _check(
        all(
            key(value) == key(record["measured_step"][k])
            for k, value in rows[0].items()
            if k != "values"
        ),
        "nominal measurements disagree",
    )
    for row in rows:
        _check(
            all(_numeric(row[k]) and row[k] > 0 for k in ("volume_mm3", "area_mm2"))
            and type(row["faces"]) is int
            and row["faces"] > 0
            and type(row["boundary_euler"]) is int,
            "invalid geometry summary",
        )
        _vector(row["bounds"], 6)
        _check(
            all(row["bounds"][i] < row["bounds"][i + 3] for i in range(3)),
            "invalid setting envelope",
        )
        _check(
            ("inertia_mm5" in row) == extended and ("center_mm" in row) == extended,
            "inconsistent measurement coverage",
        )
        if extended:
            _vector(row["inertia_mm5"], 9)
            _vector(row["center_mm"], 3)
