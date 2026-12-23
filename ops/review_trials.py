"""Shuffled image-only mechanical review, followed by independent STEP comparisons."""

import argparse
import json
import secrets
import subprocess
import zlib
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import critic, edits, session, viewport
from data_gen.cad.slices import png
from data_gen.run import write
from data_gen.strict import key, loads

DEFECTS = {
    "flange": ["keep", "missing", "misplaced", "wrong_size"],
    "bracket": ["keep", "blocked", "misplaced", "wrong_size"],
    "fork": ["keep", "blocked", "misplaced", "wrong_size"],
    "sleeve": ["keep", "missing", "misplaced", "wrong_size"],
}


def parts():
    # The last machining operation is the review target. Include oversized
    # cutters in Z or Y to avoid relying on exactly coincident end faces.
    return {
        "flange": {
            "brief": "Round flange R24, height 8, central R7 bore. Four R3 through holes on the cardinal axes at radius 17. Inspect the east (+X) mounting hole.",
            "bounds": [-24, -24, 0, 24, 24, 8],
            "base": [
                ["z", 0, 0, 0, 8, 24],
                ["z", 0, 0, -1, 10, 7],
                ["z", 0, 17, -1, 10, 3],
                ["z", -17, 0, -1, 10, 3],
                ["z", 0, -17, -1, 10, 3],
            ],
            "cuts": [
                ["z", 17, 0, -1, 10, 3],
                None,
                ["z", 17, 5, -1, 10, 3],
                ["z", 17, 0, -1, 10, 5],
            ],
            "window": ["box", 11, -6, -1, 12, 15, 10],
            "views": ["top", "bottom", "upper_front_right"],
        },
        "bracket": {
            "brief": "L bracket 48 wide, 26 deep, 32 high with 6 thick foot and rear wall. Two through holes in foot. Rear wall requires one R5 through bore along Y at X24 Z21.",
            "bounds": [0, 0, 0, 48, 26, 32],
            "base": [
                ["box", 0, 0, 0, 48, 26, 32],
                ["box", -1, -1, 6, 50, 21, 27],
                ["z", 8, 9, -1, 8, 3],
                ["z", 40, 9, -1, 8, 3],
            ],
            "cuts": [
                ["y", 24, 19, 21, 8, 5],
                ["y", 24, 19, 21, 4, 5],
                ["y", 15, 19, 21, 8, 5],
                ["y", 24, 19, 21, 8, 3],
            ],
            "window": ["box", 9, 19, 15, 21, 8, 12],
            "views": ["front", "back", "upper_front_right"],
        },
        "fork": {
            "brief": "Fork 32 wide by 48 long by 10 high. One R4 heel hole at X16 Y8. An open centered 12 wide slot runs from Y18 through the +Y end and full height.",
            "bounds": [0, 0, 0, 32, 48, 10],
            "base": [["box", 0, 0, 0, 32, 48, 10], ["z", 16, 8, -1, 12, 4]],
            "cuts": [
                ["box", 10, 18, -1, 12, 31, 12],
                ["box", 10, 18, 4, 12, 31, 7],
                ["box", 5, 18, -1, 12, 31, 12],
                ["box", 7, 18, -1, 18, 31, 12],
            ],
            "window": ["box", 4, 17, -1, 22, 32, 12],
            "views": ["top", "back", "upper_back_left"],
        },
        "sleeve": {
            "brief": "Vertical sleeve, R18 outside, R10 inside, height 36. One 8 wide radial slot centered on +X through the wall, open at the top and extending down to Z24. No bottom slot.",
            "bounds": [-18, -18, 0, 18, 18, 36],
            "base": [["z", 0, 0, 0, 36, 18], ["z", 0, 0, -1, 38, 10]],
            "cuts": [
                ["box", 8, -4, 24, 12, 8, 13],
                None,
                ["box", 8, -4, -1, 12, 8, 13],
                ["box", 6, -7, 24, 14, 14, 13],
            ],
            "window": ["box", 5, -8, -1, 16, 16, 38],
            "views": ["right", "top", "upper_front_right"],
        },
    }


def program_for(part, cut):
    shapes = part["base"] + ([] if cut is None else [cut])
    return [
        {"id": f"feature{i}", "shape": s, "op": "cut" if i else "add"}
        for i, s in enumerate(shapes)
    ]


def preview(part, cut, root):
    program = program_for(part, cut)
    row = session.measure(program, part["bounds"], {}, [], root)
    if row["status"] != "pass":
        raise ValueError("trial build failed")


def build(part, cut, root):
    root.mkdir()
    preview(part, cut, root)
    return root / "preview/part.step"


def panels(step, views):
    report, image = viewport.inspect(step, {"preset": "full"})
    side = report["side"]
    raw = zlib.decompress(image[41:-16])
    rows = np.frombuffer(raw, dtype=np.uint8).reshape(2 * side, 1 + 7 * side * 3)
    if rows[:, 0].any():
        raise ValueError("unexpected image encoding")
    tiles = rows[:, 1:].reshape(2, side, 7, side, 3)
    indices = [report["panel_order"].index(v) for v in views]
    return np.hstack([tiles[i // 7, :, i % 7] for i in indices])


def generate(folder):
    folder.mkdir(mode=0o700)
    cases = {}
    public = {}
    for name, part in parts().items():
        order = list(range(len(part["cuts"])))
        secrets.SystemRandom().shuffle(order)
        images = []
        cases[name] = order
        for index in order:
            with TemporaryDirectory() as tmp:
                step = build(part, part["cuts"][index], Path(tmp) / "trial")
                images.append(panels(step, part["views"]))
        image = png(np.vstack(images))
        (folder / f"{name}.png").write_bytes(image)
        public[name] = {
            **{k: part[k] for k in ("bounds", "brief", "views")},
            "png_sha256": sha256(image).hexdigest(),
        }
    truth = {"order": cases, "nonce": secrets.token_hex(32), "fixture_id": key(parts())}
    write(folder / "private.json", truth)
    write(folder / "brief.json", {"parts": public, "commitment": key(truth)})
    return public


def predictions(data):
    if not isinstance(data, dict) or data.keys() != parts().keys():
        raise ValueError("expected one row list per family")
    for answers in data.values():
        if not isinstance(answers, list) or len(answers) != 4:
            raise ValueError("expected four judgments")
        for answer in answers:
            if answer in ("keep", "uncertain"):
                continue
            if (
                not isinstance(answer, dict)
                or set(answer) != {"code", "cut"}
                or answer["code"] not in critic.CODES
                or not isinstance(answer["cut"], list)
                or not answer["cut"]
                or answer["cut"][0] not in ("box", "y", "z")
            ):
                raise ValueError("invalid correction")
            edits.policy({"windows": [answer["cut"]]})
    return data


def delta(before, after, rule):
    result = edits.compare_files(before, after, rule)
    if result["status"] == "unverified":
        raise ValueError("indeterminate material comparison")
    return result


def repair(part, cut, root, original, target):
    try:
        fixed = build(part, cut, root)
        after = delta(fixed, target, {})["symmetric_difference_mm3"]
        outside = delta(original, fixed, {"windows": [part["window"]]})["outside_mm3"]
        return after, outside
    except (ValueError, OSError, subprocess.SubprocessError):
        # A failed proposal stays in the denominator, never as a zero residual.
        return None, None


def score(folder):
    answers = predictions(loads((folder / "answers.json").read_bytes()))
    brief = loads((folder / "brief.json").read_bytes())
    for name in parts():
        if (
            sha256((folder / f"{name}.png").read_bytes()).hexdigest()
            != brief["parts"][name]["png_sha256"]
        ):
            raise ValueError("changed image")
    truth = loads((folder / "private.json").read_bytes())
    if key(truth) != brief["commitment"] or truth["fixture_id"] != key(parts()):
        raise ValueError("changed fixtures")
    rows = []
    for name, part in parts().items():
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = build(part, part["cuts"][0], root / "target")
            for i, (answer, choice) in enumerate(
                zip(answers[name], truth["order"][name], strict=True)
            ):
                original = build(part, part["cuts"][choice], root / f"before{i}")
                before = delta(original, target, {})["symmetric_difference_mm3"]
                if (before == 0) != (choice == 0):
                    raise ValueError("ambiguous control")
                after = before
                outside = 0
                if isinstance(answer, dict):
                    after, outside = repair(
                        part, answer["cut"], root / f"after{i}", original, target
                    )
                rows.append(
                    {
                        "family": name,
                        "row": i,
                        "expected": DEFECTS[name][choice],
                        "decision": answer,
                        "before_mm3": before,
                        "after_mm3": after,
                        "outside_mm3": outside,
                    }
                )
    summary = {
        "cases": len(rows),
        "correct_diagnoses": sum(
            (
                r["decision"]["code"]
                if isinstance(r["decision"], dict)
                else r["decision"]
            )
            == r["expected"]
            for r in rows
        ),
        "controls": sum(r["before_mm3"] == 0 for r in rows),
        "preserved_controls": sum(
            r["before_mm3"] == 0 and r["decision"] == "keep" for r in rows
        ),
        "repairs_attempted": sum(isinstance(r["decision"], dict) for r in rows),
        "exact_recoveries": sum(
            r["before_mm3"] > 0 and r["after_mm3"] == 0 and r["outside_mm3"] == 0
            for r in rows
        ),
        "unverified_repairs": sum(r["after_mm3"] is None for r in rows),
        "worse": sum(
            r["after_mm3"] is not None and r["after_mm3"] > r["before_mm3"]
            for r in rows
        ),
        "outside_changes": sum(
            r["outside_mm3"] is not None and r["outside_mm3"] > 0 for r in rows
        ),
        "abstained": sum(r["decision"] == "uncertain" for r in rows),
    }
    write(
        folder / "score.json",
        {"summary": summary, "rows": rows, "answers_id": key(answers)},
    )
    return summary


def reviewer_summary(rows):
    # Compare the raw response with the label even when the independent
    # coverage policy subsequently blocked an attempted clearance.
    counts = {
        "cases": 0,
        "controls": 0,
        "defects": 0,
        "detected": 0,
        "correct_code": 0,
        "missed": 0,
        "false_alarms": 0,
        "correct_controls": 0,
        "abstained": 0,
        "unavailable": 0,
        "coverage_blocks": 0,
        "calls": 0,
    }
    for row in rows:
        control = row["expected"] == "keep"
        counts["cases"] += 1
        counts["controls" if control else "defects"] += 1
        counts["calls"] += row["calls"]
        counts["coverage_blocks"] += int(row["status"] == "insufficient_visibility")
        decision = row.get("decision", {})
        if decision.get("verdict") == "suspected":
            counts["false_alarms" if control else "detected"] += 1
            counts["correct_code"] += int(decision["code"] == row["expected"])
        elif decision.get("verdict") == "no_issue_observed":
            counts["correct_controls" if control else "missed"] += 1
        elif decision.get("verdict") == "unverified":
            counts["abstained"] += 1
        else:
            counts["unavailable"] += 1
    return counts


def review(folder, script):
    """Run the production critic protocol with fresh processes, no answer mounts."""
    folder.mkdir(mode=0o700)
    cases = [
        (name, i) for name, part in parts().items() for i in range(len(part["cuts"]))
    ]
    secrets.SystemRandom().shuffle(cases)
    write(folder / "private.json", {"order": cases, "fixtures": key(parts())})
    reviewer = critic.Reviewer(script, folder / "private.json", [])
    with (folder / "predictions.jsonl").open("x") as stream:
        for j, (name, index) in enumerate(cases):
            part = parts()[name]
            public = {
                "brief": part["brief"],
                "bounds": part["bounds"],
                "parameters": {},
            }
            record = {"values": {}, "adapter_sha256": reviewer.digest, "family": name}

            def render(root, _, part=part, index=index):
                preview(part, part["cuts"][index], root)

            critic.review(public, folder / f"trial-{j}", reviewer, record, render, [])
            print(json.dumps(record, allow_nan=False), file=stream, flush=True)
    predictions_path = folder / "predictions.jsonl"
    records = [loads(line) for line in predictions_path.read_bytes().splitlines()]
    rows = [
        {**r, "expected": DEFECTS[name][i]}
        for r, (name, i) in zip(records, cases, strict=True)
    ]
    summary = reviewer_summary(rows)
    write(
        folder / "score.json",
        {
            "summary": summary,
            "rows": rows,
            "adapter_sha256": reviewer.digest,
            "predictions_id": key(records),
        },
    )
    return summary


def loop_case(root, name, index, reviewer):
    """A known-drawing repair policy, not autonomous design generation."""
    part = parts()[name]
    # Independent literal inspection probes and replacement tools. Do not use
    # the reference cutter or a private verdict to choose an author action.
    replacement, clear, keep = {
        "flange": (
            ["z", 17, 0, -2, 12, 3],
            ["z", 17, 0, 0, 8, 3],
            ["ring_z", 17, 0, 0, 8, 3, 5],
        ),
        "bracket": (
            ["y", 24, 18, 21, 10, 5],
            ["y", 24, 20, 21, 6, 5],
            ["ring_y", 24, 20, 21, 6, 5, 7],
        ),
        "fork": (
            ["box", 10, 18, -2, 12, 32, 14],
            ["box", 10, 18, 0, 12, 30, 10],
            ["box", 7, 18, 0, 3, 30, 10],
        ),
        "sleeve": (
            ["box", 7, -4, 24, 13, 8, 14],
            ["box", 11, -4, 24, 5, 8, 12],
            ["box", 11, 4, 24, 4, 2, 12],
        ),
    }[name]
    task = {
        "schema": "data-gen/task/1",
        "public": {"brief": part["brief"], "parameters": {}, "bounds": part["bounds"]},
        "private": {
            "regions": [
                {"id": "clear", "expect": "void", "shape": clear},
                {"id": "keep", "expect": "material", "shape": keep},
            ]
        },
    }
    initial = program_for(part, part["cuts"][index])
    feature = {"id": f"feature{len(part['base'])}", "op": "cut", "shape": replacement}

    def scripted(request):
        if not request["previous"]:
            return {"tool": "build", "program": initial}
        if request["feedback"].get("review", {}).get("verdict") == "suspected":
            return {"tool": "edit", "steps": [feature]}
        return {"tool": "submit"}

    reviewer.repair_scope = critic.RepairScope(
        {"windows": [part["window"]], "minimum_change_mm3": 0.001}
    )
    result = session.run(
        task, root, scripted, "fixed drawing correction", 4, reviewer=reviewer
    )
    reviews = result["reviews"]
    return {
        "family": name,
        "status": result["status"],
        "author_turns": result["turns"],
        "review_calls": sum(r["calls"] for r in reviews),
        "reviews": len(reviews),
        "first_decision": reviews[0].get("decision") if reviews else None,
        "repair_audit_id": result.get("repair_audit_id"),
    }


def loop(folder, script):
    folder.mkdir(mode=0o700)
    cases = [
        (name, i) for name, part in parts().items() for i in range(len(part["cuts"]))
    ]
    secrets.SystemRandom().shuffle(cases)
    write(folder / "private.json", {"order": cases, "fixtures": key(parts())})
    reviewer = critic.Reviewer(script, folder / "private.json", [])
    rows = []
    with (folder / "sessions.jsonl").open("x") as stream:
        for j, (name, index) in enumerate(cases):
            row = loop_case(folder / f"trial-{j}", name, index, reviewer)
            rows.append(row)
            print(json.dumps(row, allow_nan=False), file=stream, flush=True)
    # Score frozen sessions with separate reference STEP builds; never consult
    # a reference when deciding whether to edit, roll back or release.
    for j, (row, (name, index)) in enumerate(zip(rows, cases, strict=True)):
        row["expected"] = DEFECTS[name][index]
        row["exact"] = False
        if row["status"] != "passed_checks":
            continue
        part = parts()[name]
        with TemporaryDirectory() as tmp:
            target = build(part, part["cuts"][0], Path(tmp) / "target")
            row["residual_mm3"] = delta(folder / f"trial-{j}/model.step", target, {})[
                "symmetric_difference_mm3"
            ]
            row["exact"] = row["residual_mm3"] == 0
    summary = {
        "cases": len(rows),
        "passed_checks": sum(r["status"] == "passed_checks" for r in rows),
        "review_calls": sum(r["review_calls"] for r in rows),
        "preserved_controls": sum(
            r["expected"] == "keep" and r["reviews"] == 1 and r["exact"] for r in rows
        ),
        "verified_repairs": sum(
            r["expected"] != "keep"
            and r["reviews"] == 2
            and r["repair_audit_id"] is not None
            and r["exact"]
            for r in rows
        ),
        "wrong_releases": sum(
            r["status"] == "passed_checks" and not r["exact"] for r in rows
        ),
    }
    write(
        folder / "score.json",
        {"summary": summary, "rows": rows, "adapter_sha256": reviewer.digest},
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "score", "review", "loop"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--reviewer", type=Path)
    args = parser.parse_args()
    if (args.action in ("loop", "review")) != (args.reviewer is not None):
        parser.error(
            "review and loop require --reviewer; other actions do not accept it"
        )
    if args.action == "loop":
        summary = loop(args.directory, args.reviewer)
        print(json.dumps(summary))
        return int(
            summary["preserved_controls"] + summary["verified_repairs"]
            != summary["cases"]
        )
    if args.action == "review":
        summary = review(args.directory, args.reviewer)
        print(json.dumps(summary))
        return int(summary["unavailable"] > 0)
    print(
        json.dumps((generate if args.action == "generate" else score)(args.directory))
    )


if __name__ == "__main__":
    raise SystemExit(main())
