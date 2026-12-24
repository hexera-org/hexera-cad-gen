"""Frozen slider-crank sizing under stroke, timing and tool-post limits."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger
from data_gen.cad import crank, critic, history, recipes
from data_gen.isolation import ROOT
from data_gen.program import number
from data_gen.recheck import stable_step
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot, hinge_pilot, mechanical_vision, mount_concepts

CASES = (
    (10, [20.35, 21.05], [27, 51], 32, [1.084, 1.103], [22, -11]),
    (-14, [28.85, 29.65], [32, 64], 36, [1.11, 1.13], [27, 14]),
    (20, [37.85, 38.65], [38, 79], 40, [1.14, 1.16], [34, -17]),
)
FIELDS = ("crank_mm", "rod_mm", "bore_radius_mm", "link_width_mm")
PROMPT = (
    'Size an offset quick-return slider crank in mm. Return only JSON {"crank_mm":R,"rod_mm":L,"bore_radius_mm":B,"link_width_mm":W}. '
    "R and L are pivot spacings. The crank rotates CCW around (0,0). The slider pivot travels along Y=guide_y_mm on the right-hand solution. "
    "Ensure full rotation, slider pivot X within guide_x_mm, peak-to-peak slider travel within stroke_mm, maximum absolute rod angle from +X <= max_rod_deg. "
    "return_ratio is the longer divided by shorter half-stroke duration at constant input speed; keep it inside the interval. "
    "These limits must hold for simultaneous independent errors in R and L of +/-0.05 mm and guide Y +/-0.2 mm. "
    "Both links are rectangular flat bars width W with W/2 overhang at both ends. Crank occupies Z=0..4, rod Z=5..9. Slider is 10 mm square centered on its pivot at Z=0..4. "
    "The fixed tool post has radius 2 at post_xy_mm, Z=5..9. Keep all four bodies separated by minimum_mm during nominal operation. "
    "All five pivot bores have radius B. For exact pin_radius_mm maintain radial_gap_mm after +/-0.02 bore error. Minimum edge and between-bore web 2 mm after that error. "
    "Choose R in 8..22, L in 30..80, W in 8..12 and B in 1.9..2.2. All to 0.01 mm grid. Favor low stock volume and robust margins."
)


def contract(case):
    h, stroke, guide, angle, ratio, _ = case
    return {
        "guide_y_mm": h,
        "stroke_mm": stroke,
        "guide_x_mm": guide,
        "max_rod_deg": angle,
        "return_ratio": ratio,
        "minimum_mm": 0.5,
        "pin_radius_mm": 1.9,
        "radial_gap_mm": [0.06, 0.14],
    }


def request(case):
    data = {**contract(case), "post_xy_mm": case[-1]}
    wire = grid_pilot._generation_body({"public": data})
    wire.update(
        instructions=PROMPT,
        max_output_tokens=4096,
        metadata={"data_gen_request": key(["crank/1", PROMPT, data])},
    )
    return wire


def jobs():
    return [("crank", i, request(c)) for i, c in enumerate(CASES)]


def plan():
    return {
        "schema": "crank/1",
        "wires": [key(w) for _, _, w in jobs()],
        "rule": "Nominal full-cycle STEP clearance; eight independent R/L/Y error corners for stroke, angle, travel and time ratio; both bore error limits and webs. No retry.",
        "limits": {
            **astra_pilot.LIMITS,
            "max_output": 4096,
            "tokens": 3 * 6144,
            "calls": 3,
            "micro_usd": 770000,
        },
    }


def run(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 77
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit external synthetic 77 cent campaign required")
    return mount_concepts._collect(root, plan(), jobs())


def dimensions(answer):
    if not isinstance(answer, dict) or set(answer) != set(FIELDS):
        raise ValueError("invalid crank drawing")
    for k, (low, high) in zip(
        FIELDS, ((8, 22), (30, 80), (1.9, 2.2), (8, 12)), strict=True
    ):
        x = number(answer[k])
        if not low <= x <= high or abs(100 * x - round(100 * x)) > 1e-8:
            raise ValueError("invalid dimension")
    return [answer[k] for k in FIELDS]


def _bar(folder, spacing, width, radius, z, *, relief=None):
    end = width / 2
    shape = ["box", -end, -end, z, spacing + width, width, 4]
    program = [{"id": "blank", "op": "add", "shape": shape}]
    gauges = []
    for i, x in enumerate((0, spacing) if spacing else (0,)):
        program.append(
            {"id": f"pivot{i}", "op": "cut", "shape": ["z", x, 0, z - 1, 6, radius]}
        )
        gauges.extend(
            [
                {
                    "id": f"bore{i}",
                    "shape": ["z", x, 0, z, 4, radius],
                    "expect": "void",
                },
                {
                    "id": f"rim{i}",
                    "shape": ["ring_z", x, 0, z, 4, radius, radius + 1],
                    "expect": "material",
                },
            ]
        )
    if relief is not None:
        side, low, high, depth = relief
        program.append(
            {
                "id": "relief",
                "op": "cut",
                "shape": [
                    "box",
                    low,
                    end - depth if side == 1 else -end - 1,
                    z - 1,
                    high - low,
                    depth + 1,
                    6,
                ],
            }
        )
    return (
        hinge_pilot._build(
            folder,
            "Flat slider-crank member with through pivots.",
            [-end, -end, z, spacing + end, end, z + 4],
            program,
            gauges,
            {},
        )
        / "model.step"
    )


def fixture(folder, xy):
    x, y = xy
    shape = ["z", x, y, 5, 4, 2]
    return (
        hinge_pilot._build(
            folder,
            "Stationary tool post.",
            [x - 2, y - 2, 5, x + 2, y + 2, 9],
            [{"id": "post", "op": "add", "shape": shape}],
            [{"id": "core", "shape": shape, "expect": "material"}],
            {},
        )
        / "model.step"
    )


def corners(drawing, rule):
    r, L, b, w = drawing
    rows = []
    for dr, dl, dh in product((-0.05, 0.05), (-0.05, 0.05), (-0.2, 0.2)):
        m = crank.kinematics(r + dr, L + dl, rule["guide_y_mm"] + dh)
        if not m["failures"]:
            crank.check_limits(m, rule)
        rows.append({"errors_mm": [dr, dl, dh], **m})
    gap = b - rule["pin_radius_mm"]
    low, high = rule["radial_gap_mm"]
    return {
        "corners": rows,
        "bore_ok": gap - 0.02 >= low - crank.EPS and gap + 0.02 <= high + crank.EPS,
        "web_mm": min(min(w, 10) / 2 - b - 0.02, min(r, L) - 0.05 - 2 * (b + 0.02)),
    }


def evaluate(folder, case, answer):
    try:
        drawing = dimensions(answer)
    except ValueError:
        return {"status": "invalid_output"}
    r, L, b, w = drawing
    rule = contract(case)
    folder.mkdir(mode=0o700)
    files = [
        _bar(folder / "crank", r, w, b, 0),
        _bar(folder / "rod", L, w, b, 5),
        _bar(folder / "slider", 0, 10, b, 0),
        fixture(folder / "fixture", case[-1]),
    ]
    for f in files:
        history.recover(f, replay=True)
    ledger.durable(folder / "contract.json", rule)
    nominal = crank.run(folder / "nominal", files, rule)
    checks = corners(drawing, rule)
    ledger.durable(folder / "stack.json", checks)
    passed = sum(not row["failures"] for row in checks["corners"])
    ok = (
        nominal["status"] == "clear"
        and checks["bore_ok"]
        and checks["web_mm"] >= 2 - crank.EPS
        and passed == 8
    )
    return {
        "status": "pass" if ok else "fail",
        "nominal": nominal["status"],
        "audit_id": nominal["audit_id"],
        "corners_passed": passed,
        "web_mm": checks["web_mm"],
        "bore_ok": checks["bore_ok"],
        "stock_mm3": 4 * ((r + L + 2 * w) * w + 100),
        "failures": sorted(
            set(nominal["failures"])
            | {f for row in checks["corners"] for f in row["failures"]}
        ),
        "poses": sum(p["poses"] for p in nominal.get("paths", [])),
    }


def _compare(work, out):
    for path in work.rglob("*"):
        if path.name not in (
            "model.step",
            "model.step.json",
            "audit.json",
            "score.json",
            "stack.json",
            "contract.json",
            "report.json",
            "delta.json",
            "after.png",
        ):
            continue
        if path.read_bytes() != critic._artifact(out, str(path.relative_to(work))):
            raise ValueError("changed crank evidence")


def score(root, *, replay=False):
    answers = mount_concepts._restore(root, plan(), jobs())
    out = root / "verification"
    if replay:
        recipes.private(out)
    elif out.exists() or out.is_symlink():
        raise ValueError("use replay")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            runs = [
                pool.submit(evaluate, work / str(i), case, answers[i])
                for i, case in enumerate(CASES)
            ]
            result = {
                "answers_id": key(answers),
                "rows": [job.result() for job in runs],
                "manufacturing_qualified": False,
            }
        ledger.durable(work / "score.json", result)
        if replay:
            _compare(work, out)
        else:
            work.rename(out)
    return result


def _perturb(folder, case, drawing, index, *, relief=None):
    """Rebuild all three moving solids, independently of the nominal histories."""
    r, L, b, w = drawing
    rule = contract(case)
    dx, dl, dh = corners(drawing, rule)["corners"][index]["errors_mm"]
    rule["guide_y_mm"] += dh
    files = []
    for name, span, width, z in (
        ("crank", r + dx, w, 0),
        ("rod", L + dl, w, 5),
        ("slider", 0, 10, 0),
    ):
        steps = [("add", ["box", -width / 2, -width / 2, z, span + width, width, 4])]
        for x in [0, span] if span else [0]:
            steps.append(("cut", ["z", x, 0, z - 1, 6, b - 0.02]))
        if name == "rod" and relief is not None:
            side, low, high, depth = relief
            steps.append(
                (
                    "cut",
                    [
                        "box",
                        low,
                        width / 2 - depth if side == 1 else -width / 2 - 1,
                        z - 1,
                        high - low,
                        depth + 1,
                        6,
                    ],
                )
            )
        files.append(mechanical_vision.make(steps, folder / name))
    files.append(
        mechanical_vision.make([("add", ["z", *case[-1], 5, 4, 2])], folder / "post")
    )
    # Preview exports carry the kernel clock; stabilize only this header
    # field before hashing and measuring. Retain the complete pose evidence.
    return crank.check(
        [stable_step(f.read_bytes()) for f in files], rule, tight=relief is not None
    )


def stress(root):
    answers = mount_concepts._restore(root, plan(), jobs())

    def sample(job):
        i, j = job
        with TemporaryDirectory() as tmp:
            result = _perturb(Path(tmp), CASES[i], dimensions(answers[i]), j)
            return {
                "case": i,
                "corner": j,
                "status": result["status"],
                "failures": result["failures"],
                "clear_pairs": sum(
                    p["status"] == "clear" for p in result.get("paths", [])
                ),
                "poses": sum(p["poses"] for p in result.get("paths", [])),
            }

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(sample, product(range(len(CASES)), range(8))))
    return {"rows": rows, "manufacturing_qualified": False}


POSTS = ([22, -6], [27, 7], [34, -6])


def obstruct(root, *, replay=False):
    answers = mount_concepts._restore(root, plan(), jobs())
    base = root / "verification"
    scores = loads(critic._artifact(base, "score.json"))
    if scores["answers_id"] != key(answers) or any(
        r["status"] != "pass" for r in scores["rows"]
    ):
        raise ValueError("requires passing original drawings")
    output = root / "obstructed"
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("use replay")
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        rows = []
        for i, case in enumerate(CASES):
            original = base / str(i)
            nominal = loads(critic._artifact(original, "nominal/audit.json"))
            if key(nominal) != scores["rows"][i]["audit_id"]:
                raise ValueError("changed original audit")
            folder = work / str(i)
            folder.mkdir(mode=0o700)
            files = [original / name / "model.step" for name in crank.PARTS[:3]]
            files.append(fixture(folder / "fixture", POSTS[i]))
            result = crank.run(folder / "sweep", files, contract(case))
            if result["step_sha256"][:3] != nominal["step_sha256"][:3]:
                raise ValueError("changed moving parts")
            rows.append(result)
        ledger.durable(work / "report.json", rows)
        if replay:
            _compare(work, output)
        else:
            work.rename(output)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("run", "score", "replay", "stress", "obstruct", "replay-obstruct"),
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    if args.action == "run":
        result = run(args.root, consent=args.send_synthetic, cents=args.approve_cents)
    elif args.action == "stress":
        result = stress(args.root)
    elif args.action in ("obstruct", "replay-obstruct"):
        result = obstruct(args.root, replay=args.action == "replay-obstruct")
    else:
        result = score(args.root, replay=args.action == "replay")
    print(json.dumps(result))
