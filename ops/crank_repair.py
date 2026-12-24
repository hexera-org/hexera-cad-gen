"""Repair only the rod edge in a pinned synthetic crank obstruction study."""

import argparse
import base64
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import ledger
from data_gen.cad import attachment, crank, critic, edits, history, paired, recipes
from data_gen.isolation import ROOT
from data_gen.program import number
from data_gen.strict import key, loads

from . import crank_pilot as pilot
from . import grid_pilot, mount_concepts

DRAWINGS = "1d9dd1b7591378b11f21e9898621244a7239c234ba6526208e9dad3dbd24d4d2"
REPORT = "753f360009e52b9547a8e3851b51806de43fe381a63fbd7a9f3d2d19ff386dad"
SECTIONS = "7570acacb0e7d032e48227a8b40a20a8c49c608b8d89a4aa2443fc22188fa16b"
PROMPT = (
    'Repair a collision on the edge of a connecting rod. Return JSON only {"relief":[side,xmin,xmax,depth]}. '
    "Use mm in the LOCAL rod frame. Rod is a rectangular bar: pivot centers (0,0) and (rod_mm,0), width link_width_mm about Y=0. "
    "Crank pin in world is (crank_mm*cos(theta), crank_mm*sin(theta)), rod points to slider moving along world Y=guide_y_mm to its right. "
    "Circular stationary obstacle R2 at post_xy_mm. Collision image is in rod coordinates with 18 mm square panels normal to X,Y,Z; "
    "navy rod, cyan post, red overlap. The measured witness need not be the worst position. "
    "Cut a single rectangular through notch from LOCAL +Y edge (side=1) or -Y edge (side=-1) inward by depth. "
    "Require 0.5 mm separation everywhere throughout full rotation, also with independent crank and rod spacing errors +/-0.05 mm and guide Y +/-0.2 mm. "
    "Allow extra clearance. The swept post moves along X too. Use 0.1 mm increments, xmin>=6, xmax<=rod_mm-6.1, width 1..18, depth 0.5..2.5. "
    "Minimize removed material subject to robust clearance. No other changes allowed."
)


def inputs(root):
    drawings = mount_concepts._restore(root, pilot.plan(), pilot.jobs())
    rows = loads(critic._artifact(root, "obstructed/report.json"))
    if key(drawings) != DRAWINGS or key(rows) != REPORT:
        raise ValueError("unreviewed linkage or obstruction")
    return drawings, rows


def solids(root, i, row):
    paths = [f"verification/{i}/{name}/model.step" for name in crank.PARTS[:3]] + [
        f"obstructed/{i}/fixture/model.step"
    ]
    blobs = [critic._artifact(root, name) for name in paths]
    if [attachment.digest(b) for b in blobs] != row["step_sha256"]:
        raise ValueError("changed linkage geometry")
    return blobs


def section(blobs, i, row):
    witness = next(p for p in row["paths"] if p["parts"] == ["rod", "fixture"])
    x, y, angle = witness["pose"][1]
    px, py = pilot.POSTS[i]
    u = (px - x) * math.cos(angle) + (py - y) * math.sin(angle)
    v = -(px - x) * math.sin(angle) + (py - y) * math.cos(angle)
    # The post is circular and invariant to rotation about its own Z axis.
    report, png = paired.overlay(
        blobs[1],
        blobs[3],
        [{"focus_mm": [u, v, 7], "width_mm": 18}],
        offsets=[[0, 0, 0], [u - px, v - py, 0]],
    )
    return {
        "angle_deg": 360 * witness["fraction"],
        "post_in_rod_mm": [round(u, 5), round(v, 5)],
        "overlap_mm3": round(witness["measurement"]["overlap_mm3"], 5),
        "image_id": report["png_sha256"],
    }, png


def prepare(root):
    drawings, rows = inputs(root)
    images = [section(solids(root, i, row), i, row) for i, row in enumerate(rows)]
    if key([data for data, _ in images]) != SECTIONS:
        raise ValueError("unreviewed witness images")
    jobs = []
    for i, (witness, png) in enumerate(images):
        public = {
            **drawings[i],
            "post_xy_mm": pilot.POSTS[i],
            "guide_y_mm": pilot.CASES[i][0],
            "witness": {k: v for k, v in witness.items() if k != "image_id"},
        }
        wire = grid_pilot._generation_body({"public": public})
        wire["input"] = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": "Repair this JSON design: "
                        + json.dumps(public, sort_keys=True),
                    },
                    {
                        "type": "input_image",
                        "detail": "low",
                        "image_url": "data:image/png;base64,"
                        + base64.b64encode(png).decode("ascii"),
                    },
                ],
            }
        ]
        wire.update(
            instructions=PROMPT,
            max_output_tokens=4096,
            metadata={
                "data_gen_request": key(["crank-relief/1", PROMPT, wire["input"]])
            },
        )
        jobs.append(("relief", i, wire))
    return {
        **pilot.plan(),
        "schema": "crank-relief/1",
        "sections": SECTIONS,
        "report": REPORT,
        "drawings": DRAWINGS,
        "rule": "One restricted relief, no added or unrelated removed material, full turnover nominal and all eight spacing/guide corners. No retries.",
        "wires": [key(w) for _, _, w in jobs],
    }, jobs


def run(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 77
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 77 cent synthetic section transfer consent required")
    return mount_concepts._collect(root / "relief", *prepare(root))


def relief(answer, length):
    if (
        not isinstance(answer, dict)
        or set(answer) != {"relief"}
        or not isinstance(answer["relief"], list)
        or len(answer["relief"]) != 4
    ):
        raise ValueError("invalid rod drawing")
    side, a, b, depth = map(number, answer["relief"])
    if (
        side not in (-1, 1)
        or a < 6
        or b > length - 6.1 + 1e-9
        or not 1 - 1e-9 <= b - a <= 18 + 1e-9
        or not 0.5 <= depth <= 2.5
        or any(abs(round(x * 10) - 10 * x) > 1e-9 for x in (a, b, depth))
    ):
        raise ValueError("out-of-scope relief")
    return side, a, b, depth


def evaluate(folder, i, blobs, case, drawing, answer, original):
    _, length, radius, width = drawing
    try:
        notch = relief(answer, length)
    except ValueError:
        return {"status": "invalid_output"}
    folder.mkdir(mode=0o700)
    rod = pilot._bar(folder / "rod", length, width, radius, 5, relief=notch)
    history.recover(rod, replay=True)
    fixed = rod.read_bytes()
    side, a, b, depth = notch
    scope = edits.policy(
        {
            "mode": "remove",
            "windows": [
                [
                    "box",
                    a,
                    width / 2 - depth if side == 1 else -width / 2,
                    5,
                    b - a,
                    depth,
                    4,
                ]
            ],
        }
    )
    delta = edits.compare(blobs[1], fixed, scope)
    ledger.durable(folder / "delta.json", delta)
    blobs[1] = fixed
    audit = crank.check(blobs, pilot.contract(case))
    ledger.durable(folder / "audit.json", audit)
    _, image = section(blobs, i, original)
    (folder / "after.png").write_bytes(image)
    rows = []
    for index in range(8):
        with TemporaryDirectory() as tmp:
            rows.append(pilot._perturb(Path(tmp), case, drawing, index, relief=notch))
    ledger.durable(folder / "stack.json", rows)
    passed = sum(row["status"] == "clear" for row in rows)
    volume = delta["removed"]["volume_mm3"]
    ok = (
        audit["status"] == "clear"
        and passed == 8
        and delta["status"] == "pass"
        and math.isclose(volume, 4 * (b - a) * depth, abs_tol=1e-6)
    )
    return {
        "status": "pass" if ok else "fail",
        "nominal": audit["status"],
        "corners_passed": passed,
        "audit_id": key(audit),
        "removed_mm3": volume,
        "outside_mm3": delta["outside_mm3"],
        "added_mm3": delta["added"]["volume_mm3"],
    }


def score(root, *, replay=False):
    drawings, rows = inputs(root)
    answers = mount_concepts._restore(root / "relief", *prepare(root))
    # Keep the original clock-dependent trial and its unresolved corner intact.
    out = root / "relief/verification-v2"
    if replay:
        recipes.private(out)
    elif out.exists() or out.is_symlink():
        raise ValueError("use replay")
    with TemporaryDirectory(dir=root / "relief") as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [
                pool.submit(
                    evaluate,
                    work / str(i),
                    i,
                    solids(root, i, row),
                    (*pilot.CASES[i][:-1], pilot.POSTS[i]),
                    pilot.dimensions(drawings[i]),
                    answers[i],
                    row,
                )
                for i, row in enumerate(rows)
            ]
            result = {
                "answers_id": key(answers),
                "rows": [job.result() for job in jobs],
                "manufacturing_qualified": False,
            }
        ledger.durable(work / "score.json", result)
        if replay:
            pilot._compare(work, out)
        else:
            work.rename(out)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "score", "replay"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-sections", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    if args.action == "run":
        result = run(args.root, consent=args.send_sections, cents=args.approve_cents)
    else:
        result = score(args.root, replay=args.action == "replay")
    print(json.dumps(result))
