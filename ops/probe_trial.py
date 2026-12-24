"""Rebuild and compare synthetic probe drives. No network access in scoring."""

import argparse
import json
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger
from data_gen.cad import attachment, critic, fit, history, recipes, session
from data_gen.isolation import ENV, kernel
from data_gen.strict import key, loads

from . import probe_checks as checks
from . import probe_concepts as concepts


def parts(kind, d):
    """Return local stock and cut specs for input and output members."""
    e, t, u = d["e"], d["t"], d["u"]
    if kind == "disk":
        r = d["R"]
        yield [e - r, -r, 0, e + r, r, t], ["z", e, 0, 0, t, r], [(0, 2)], None
    else:
        w = d["W"]
        yield (
            [-w / 2, -w / 2, 0, e + w / 2, w / 2, t],
            ["box", -w / 2, -w / 2, 0, e + w, w, t],
            [(0, 2), (e, 1)],
            None,
        )
    z = 0 if kind == "disk" else t + 1
    if kind == "link":
        L, B = d["L"], d["B"]
        yield (
            [-B / 2, -B / 2, z, L + B / 2, B / 2, z + u],
            ["box", -B / 2, -B / 2, z, L + B, B, u],
            [(0, 1), (L, 1.5)],
            None,
        )
    else:
        a, b, H = d.get("a", 0), d["b"], d["H"]
        yield (
            [-a, -H, z, b, H, z + u],
            ["box", -a, -H, z, a + b, 2 * H, u],
            [(d["p"], 1.5)],
            d.get("s"),
        )


def build(folder, spec):
    bounds, stock, holes, slot = spec
    z = bounds[2]
    height = bounds[5] - z
    program = [{"id": "stock", "op": "add", "shape": stock}]
    gauges = []

    def cut(name, shape):
        program.append({"id": name, "op": "cut", "shape": shape})
        gauge = shape.copy()
        gauge[3] = z
        gauge[4 if shape[0] == "z" else 6] = height
        gauges.append({"id": name, "expect": "void", "shape": gauge})

    for i, (x, radius) in enumerate(holes):
        cut(f"bore{i}", ["z", x, 0, z - 1, height + 2, radius])
    if slot is not None:
        cut("straight", ["box", -1.55, -slot, z - 1, 3.1, 2 * slot, height + 2])
        for i, y in enumerate((-slot, slot)):
            cut(f"end{i}", ["z", 0, y, z - 1, height + 2, 1.55])
    count = len(holes) + int(slot is not None)
    task = {
        "schema": "data-gen/task/1",
        "public": {
            "brief": "Moving inspection probe component.",
            "parameters": {},
            "bounds": bounds,
        },
        "private": {"regions": gauges, "openings": {"zmin": count, "zmax": count}},
    }
    actions = iter([{"tool": "build", "program": program}, {"tool": "submit"}])
    result = session.run(task, folder, lambda _: next(actions), "probe-trial", 2)
    if result["status"] != "passed_checks":
        raise ValueError("invalid drive component")
    step = folder / "model.step"
    record = history.recover(step, replay=True)["history"]
    if key(record["source"]["program"]) != key(program):
        raise ValueError("unbound drive construction")
    return step.read_bytes()


def _check_gap(row, expected):
    if set(row) != {"common_mm3", "distance_mm", "nearest_mm"} or key(
        row["common_mm3"]
    ) != key([0.0, 0.0]):
        raise ValueError("unexpected interference")
    if abs(fit.validate_distance(row) - expected) > checks.EPS:
        raise ValueError("wrong interface distance")


def _check_part(facts, spec, expected):
    bounds, stock, holes, _ = spec
    if (
        not math.isclose(facts["volume_mm3"], expected, rel_tol=1e-8, abs_tol=1e-6)
        or math.dist(facts["bounds_mm"], bounds) > checks.EPS
    ):
        raise ValueError("stock or volume mismatch")
    cylinders = [(x, r, True) for x, r in holes]
    if stock[0] == "z":
        cylinders.append((stock[1], stock[-1], False))
    walls = facts["walls"]
    if len(cylinders) != len(walls):
        raise ValueError("unexpected pivot count")
    for x, r, inward in cylinders:
        if not any(
            w["axis"] == "z"
            and w["inward"] is inward
            and abs(w["radius_mm"] - r) <= checks.EPS
            and all(
                math.dist(p, [x, 0, z]) <= checks.EPS
                for p, z in zip(w["rims_mm"], bounds[2::3], strict=True)
            )
            for w in walls
        ):
            raise ValueError("missing drive interface")


def verify(request, evidence):
    kind, d = request["kind"], request["drawing"]
    if (
        not isinstance(evidence, dict)
        or set(evidence) != {"request_id", "samples", "facts"}
        or evidence["request_id"] != key(request)
        or not isinstance(evidence["samples"], list)
        or len(evidence["samples"]) != 24
    ):
        raise ValueError("incomplete drive evidence")
    nominal = checks.bounds(kind, d, perturbed=False)
    for facts, spec, volume in zip(
        evidence["facts"], parts(kind, d), nominal["volume_mm3"], strict=True
    ):
        _check_part(facts, spec, volume)
    for i, row in enumerate(evidence["samples"]):
        angle = math.tau * i / 24
        if row["angle_rad"] != angle:
            raise ValueError("out of order drive pose")
        x, y, phi = checks.pose(kind, d, angle)
        p = d["L"] if kind == "link" else d["p"]
        if (
            math.dist(row["output_mm"], [x + p * math.cos(phi), y + p * math.sin(phi)])
            > checks.EPS
            or abs(row["output_mm"][1]) > checks.EPS
        ):
            raise ValueError("output guide mismatch")
        if kind == "disk":
            _check_gap(row["pair"], 0)
            _check_gap(row["release"], 0.1)
            expected = [x, d["e"] * math.sin(angle)]
            for field, shift in (("pair", 0.0), ("release", 0.1)):
                for pt, dx in zip(row[field]["nearest_mm"], (0.0, shift), strict=True):
                    if (
                        math.dist(pt[:2], [expected[0] + dx, expected[1]]) > checks.EPS
                        or not -checks.EPS <= pt[2] <= min(d["t"], d["u"]) + checks.EPS
                    ):
                        raise ValueError("wrong disk contact")
        else:
            _check_gap(row["pair"], 1)
            if kind == "yoke":
                _check_gap(row["roller"], 0.05)
                for pt, radius in zip(
                    row["roller"]["nearest_mm"], (1.5, 1.55), strict=True
                ):
                    if (
                        abs(abs(pt[0] - x) - radius) > checks.EPS
                        or abs(pt[1] - d["e"] * math.sin(angle)) > checks.EPS
                        or not d["t"] + 1 - checks.EPS
                        <= pt[2]
                        <= d["t"] + 1 + d["u"] + checks.EPS
                    ):
                        raise ValueError("wrong roller interface")
    return sum(f["volume_mm3"] for f in evidence["facts"])


def _measure(folder, kind, d, limits):
    folder.mkdir(mode=0o700)
    pair = [
        build(folder / name, spec)
        for name, spec in zip(("input", "output"), parts(kind, d), strict=True)
    ]
    request = {
        "kind": kind,
        "drawing": d,
        "step_sha256": [attachment.digest(b) for b in pair],
    }
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, blob in zip(("a", "b"), pair, strict=True):
            (work / f"{name}.step").write_bytes(blob)
        subprocess.run(
            kernel(work, "cad.probe_worker", attachment.encode(request).decode()),
            check=True,
            timeout=90,
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        evidence = loads(critic._artifact(work, "motion.json", 131072))
    volume = verify(request, evidence)
    audit = {"request": request, "evidence": evidence}
    ledger.durable(folder / "audit.json", audit)
    return {
        "status": "pass",
        "limits": limits,
        "pieces": 2,
        "volume_mm3": volume,
        "audit_id": key(audit),
        "poses": len(evidence["samples"]),
    }


def evaluate(folder, kind, d, *, margin=False):
    try:
        limits = checks.bounds(kind, d, perturbed=True, margin=margin)
    except ValueError:
        return {"status": "invalid_output"}
    if limits["failures"]:
        return {"status": "rejected", "limits": limits}
    return _measure(folder, kind, d, limits)


def stress(root, *, margin=False):
    """Offline independent STEP rebuild at each extreme, not new guesses."""
    drawings = concepts.revisions(root) if margin else concepts.drawings(root)
    cases = []
    for kind, d in zip(concepts.KINDS, drawings, strict=True):
        checks.validate(kind, d)
        for de in (-0.05, 0.05):
            for dl in (-0.05, 0.05) if kind == "link" else (0,):
                changed = {**d, "e": round(d["e"] + de, 2)}
                if kind == "link":
                    changed["L"] = round(d["L"] + dl, 2)
                cases.append((kind, changed))

    def rebuild(case):
        kind, d = case
        limits = checks.bounds(kind, d, perturbed=False, margin=margin)
        with TemporaryDirectory() as tmp:
            if limits["failures"]:
                return {"kind": kind, "status": "rejected", "limits": limits}
            result = _measure(Path(tmp) / kind, kind, d, limits)
            row = {"kind": kind, "drawing": d, **result}
            if kind == "yoke":
                row["stationary_reversal_deg"] = checks.take_up(d["e"])
            return row

    with ThreadPoolExecutor(max_workers=3) as pool:
        return {
            "drawings_id": key(drawings),
            "rows": list(pool.map(rebuild, cases)),
            "manufacturing_qualified": False,
        }


def score(root, *, replay=False, margin=False):
    drawings = concepts.revisions(root) if margin else concepts.drawings(root)
    preferred = concepts.KINDS[concepts.selection(root)["preferred"]]
    if margin:
        root = root / "margin"
    out = root / "verification"
    if replay:
        recipes.private(out)
    elif out.exists() or out.is_symlink():
        raise ValueError("use replay")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {
                k: pool.submit(evaluate, work / k, k, d, margin=margin)
                for k, d in zip(concepts.KINDS, drawings, strict=True)
            }
            rows = {k: job.result() for k, job in jobs.items()}
        result = {
            "drawings_id": key(drawings),
            "preferred": preferred,
            "rows": rows,
            "ranking": checks.rank(rows),
            "manufacturing_qualified": False,
        }
        ledger.durable(work / "score.json", result)
        if replay:
            for path in work.rglob("*"):
                if path.name not in (
                    "model.step",
                    "model.step.json",
                    "audit.json",
                    "score.json",
                ):
                    continue
                if path.read_bytes() != critic._artifact(
                    out, str(path.relative_to(work))
                ):
                    raise ValueError("changed drive evidence")
        else:
            work.rename(out)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("score", "replay", "stress"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--margin", action="store_true")
    args = parser.parse_args()
    if args.action == "stress":
        result = stress(args.root, margin=args.margin)
    else:
        result = score(args.root, replay=args.action == "replay", margin=args.margin)
    print(json.dumps(result))
