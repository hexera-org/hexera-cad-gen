"""Bounded, public-only visual review of freshly rebuilt STEP geometry."""

import subprocess
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import author, privacy
from ..recheck import stable_step
from ..run import attempt, write
from ..strict import key, loads
from . import edits, repair, viewport
from .language import lower

ROUNDS = 3
CODES = ("missing", "unexpected", "misplaced", "wrong_size", "blocked", "thin", "other")
INSTRUCTIONS = (
    "Review the nominal part against the public brief only. Decode each png_hex as a PNG image. "
    "Read panel_order row-major, each panel side pixels square. Basis rows are right, down, toward camera. "
    "Incomplete coverage is not a defect. Check recesses, placement, sizes and openings. "
    'If another view is available, return {"camera":{"direction":[0,0,1],"mode":"compare"}} '
    "or use direction toward camera, focus_mm, zoom 0.25 to 32, detail, cutaway, edges, cad_normals "
    "and mode studio, faces, normals, depth or compare. Compare shows four grazing lights, normals and depth. "
    'Cutaway hides surfaces nearer than focus. Otherwise return {"verdict":"no_issue_observed"}, '
    '{"verdict":"unverified"} or {"verdict":"suspected","code":"missing","image":0,"panel":"top","pixel":[160,160]}. '
    "Image index and panel-local pixel x,y are zero based. Use a visible location or expected feature center. "
    "Allowed codes: " + ", ".join(CODES) + ". Never claim manufacturing qualification."
)


def instructions(parameters, values):
    if values == {k: axis[0] for k, axis in parameters.items()}:
        return INSTRUCTIONS
    return INSTRUCTIONS.replace(
        "the nominal part", "the part at spec.values (not nominal)"
    )


def review_settings(parameters, variants):
    if variants:
        return repair.settings(parameters)
    return [{k: axis[0] for k, axis in parameters.items()}]


def review_folder(turn, index):
    return turn / (f"review-{index}" if index else "review")


def _geometry(review):
    return {
        key(item["values"]): item["geometry_sha256"]
        for item in review.get("samples", [review])
    }


def _artifact(root, relative, limit=4_000_000):
    path = root / relative
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size <= limit
        or path.resolve() != root.resolve() / relative
    ):
        raise ValueError("invalid review artifact")
    return path.read_bytes()


class RepairScope:
    """Private constraint: compare final material to the first reviewed design."""

    def __init__(self, rule):
        self.rule = edits.policy(rule)
        if not self.rule["windows"]:
            raise ValueError("repair requires bounded windows")

    def bind(self, root, first, public, *, output=None):
        if type(first["turn"]) is not int or not 1 <= first["turn"] <= 24:
            raise ValueError("invalid first review turn")
        timeline = loads(_artifact(root, "revisions.json"))["events"]
        baseline = next(
            (e.get("program") for e in timeline if e["turn"] == first["revision"]), None
        )
        if (
            not baseline
            or key(baseline) != first["program_id"]
            or first["status"] != "suspected"
            or first != loads(_artifact(root, f"turn-{first['turn']}/review.json"))
        ):
            raise ValueError("invalid first review")
        folder = (root if output is None else output) / "repair-checks"
        reviewed = _geometry(first)
        nominal = review_settings(public["parameters"], False)[0]
        if key(nominal) not in reviewed:
            raise ValueError("missing nominal baseline")
        folder.mkdir(mode=0o700)
        audit = {"scope": self.rule, "baseline": first["program_id"], "checks": []}
        write(folder / "audit.json", audit)

        def compare(index, values, after):
            # The original may lack a requested feature or parameter. Rebuild
            # with the public envelope only, never the final acceptance gauges.
            case = {
                "id": f"original-{index}",
                "steps": lower(baseline, values)[0],
                "values": values,
                "spec": {"bounds": public["bounds"], "regions": []},
            }
            row = attempt(case, folder, 30, preview=True)
            if (
                row.get("status") not in ("pass", "fail")
                or row.get("structure") != "pass"
            ):
                raise ValueError("unverified original")
            before = stable_step(edits._step(folder / case["id"] / "part.step"))
            digest = sha256(before).hexdigest()
            if digest != row["step_sha256"] or (
                key(values) in reviewed and digest != reviewed[key(values)]
            ):
                raise ValueError("changed original")
            result = edits.compare(before, after, self.rule)
            edits._validate(result, self.rule)
            if (
                result["before_sha256"] != digest
                or result["after_sha256"] != sha256(after).hexdigest()
            ):
                raise ValueError("unbound comparison")
            audit["checks"].append({"values": values, **result})
            write(folder / "audit.json", audit)
            return result["status"]

        return compare


def audit_id(root, manifest):
    """Only bind complete comparisons for the exact grid being released."""
    audit = loads(_artifact(root, "repair-checks/audit.json"))
    for check, item in zip(audit["checks"], manifest, strict=True):
        if (
            check["status"] != "pass"
            or check["values"] != item["values"]
            or check["after_sha256"] != item["step_sha256"]
        ):
            raise ValueError("mismatched repair evidence")
    return key(audit)


class Reviewer:
    """Freeze a trusted operator-provided adapter, never an author-supplied path."""

    def __init__(self, script, task, author_argv, *, repair_scope=None):
        if (
            not script.is_absolute()
            or script.is_symlink()
            or not script.is_file()
            or not 0 < script.stat().st_size <= 1024**2
            or script.samefile(task)
            or any(
                Path(a).is_absolute() and Path(a).is_file() and script.samefile(a)
                for a in author_argv
            )
        ):
            raise ValueError("invalid reviewer script")
        self.source = script.read_bytes()
        self.digest = sha256(self.source).hexdigest()
        self.repair_scope = repair_scope

    def __call__(self, request):
        with TemporaryDirectory() as tmp:
            script = Path(tmp) / "critic.py"
            script.write_bytes(self.source)
            return author.adapter(
                [sys.executable, "-I", "-B", str(script)], request, 120, maximum=4096
            )


def verdict(reply, images):
    if reply in ({"verdict": "no_issue_observed"}, {"verdict": "unverified"}):
        return reply
    if not isinstance(reply, dict) or set(reply) != {
        "verdict",
        "code",
        "image",
        "panel",
        "pixel",
    }:
        raise ValueError("invalid review response")
    index = reply["image"]
    pixel = reply["pixel"]
    if (
        reply["verdict"] != "suspected"
        or reply["code"] not in CODES
        or type(index) is not int
        or not 0 <= index < len(images)
        or reply["panel"] not in images[index]["panel_order"]
        or not isinstance(pixel, list)
        or len(pixel) != 2
        or not all(type(v) is int and 0 <= v < images[index]["side"] for v in pixel)
    ):
        raise ValueError("invalid visual witness")
    return reply


def validate_reply(reply, request):
    if isinstance(reply, dict) and set(reply) == {"camera"}:
        options = viewport.camera(reply["camera"])
        if (
            not request["can_request_view"]
            or "direction" not in options
            or "extended" in options
        ):
            raise ValueError("expected one detail pose")
        return reply
    return verdict(reply, request["images"])


def public_image(report, png):
    image = {
        k: report[k]
        for k in (
            "panel_order",
            "side",
            "width_mm",
            "focus_mm",
            "camera",
            "views",
            "coverage",
            "status",
        )
    }
    image["png_hex"] = png.hex()
    return image


def review_round(public, turn, reviewer, record, preview, previous, *, variants):
    settings = review_settings(public["parameters"], variants)
    if not variants:
        record["values"] = settings[0]
        return review(
            public, review_folder(turn, 0), reviewer, record, preview, previous
        )

    record.update(samples=[], calls=0)
    for index, values in enumerate(settings):
        # Reinspect even a previously clear setting on each revision, but never
        # let an unchanged suspected solid buy a different verdict.
        blocked = [
            item
            for old in previous
            for item in old["samples"]
            if item["values"] == values and item["status"] == "suspected"
        ]
        sample = {"values": values}
        record["samples"].append(sample)
        finding = review(
            public, review_folder(turn, index), reviewer, sample, preview, blocked
        )
        record["calls"] += sample["calls"]
        record["status"] = sample["status"]
        if finding is not None:
            return {**finding, "values": values}
        if sample["status"] != "no_issue_observed":
            break
    return None


def review(public, folder, reviewer, record, preview, previous):
    """The preview callback has no private gauges. Never expose the source or previous rounds."""
    record.update(status="unverified", calls=0, views=[])
    try:
        folder.mkdir(mode=0o700)
        preview(folder, record["values"])
        step = folder / "preview/part.step"
        row = loads((folder / "preview/report.json").read_bytes())
        if (
            step.is_symlink()
            or not step.is_file()
            or not 0 < step.stat().st_size <= 32 * 1024**2
        ):
            return None
        raw = step.read_bytes()
        digest = sha256(raw).hexdigest()
        stable = sha256(stable_step(raw)).hexdigest()
        if row["step_sha256"] != stable or row["status"] not in ("pass", "fail"):
            return None
        record.update(step_sha256=digest, geometry_sha256=stable)
        if any(old["geometry_sha256"] == stable for old in previous):
            record["status"] = "unchanged_geometry"
            return None
        images = []
        options = {"preset": "full"}
        for index in range(2):
            report, png = viewport.inspect(step, options, expected=digest)
            if (
                not png
                or sha256(png).hexdigest() != report["png_sha256"]
                or report["step_sha256"] != digest
            ):
                return None
            write(folder / f"view-{index}.json", report)
            (folder / f"view-{index}.png").write_bytes(png)
            record["views"].append(
                {
                    "camera": options,
                    "png_sha256": report["png_sha256"],
                    "report_id": key(report),
                    "status": report["status"],
                }
            )
            if (
                any(not v["visible_pixels"] for v in report["views"].values())
                or report["detail_limited"]
            ):
                return None
            images.append(public_image(report, png))
            request = {
                "instructions": instructions(public["parameters"], record["values"]),
                "brief": public["brief"],
                "parameters": public["parameters"],
                "spec": {"bounds": public["bounds"], "values": record["values"]},
                "images": images,
                "can_request_view": index == 0,
            }
            privacy.check_request("reviewer", request)
            record["views"][-1]["request_id"] = key(request)
            record["calls"] += 1
            reply = validate_reply(reviewer(deepcopy(request)), request)
            if "camera" in reply:
                options = reply["camera"]
                continue
            result = reply
            record["decision"] = result
            if (
                result["verdict"] == "no_issue_observed"
                and images[0]["status"] != "sampled"
            ):
                record["status"] = "insufficient_visibility"
                return None
            record["status"] = result["verdict"]
            if result["verdict"] == "suspected":
                view = images[result["image"]]
                return {
                    **result,
                    "camera": view["camera"],
                    "side": view["side"],
                    "width_mm": view["width_mm"],
                    "focus_mm": view["focus_mm"],
                    "basis": view["views"][result["panel"]]["basis"],
                }
            return None
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        ArithmeticError,
        RecursionError,
        subprocess.SubprocessError,
        privacy.Halt,
    ):
        record["status"] = "unverified"
    return None


def confirmed(root, record, program, public):
    """Bind the final revision to every required overview before hidden checks."""
    rounds = record["reviews"]
    last = rounds[-1]
    if type(record["turns"]) is not int or not 1 <= record["turns"] <= 24:
        raise ValueError("invalid review turn")
    if (
        not 1 <= len(rounds) <= ROUNDS
        or last["program_id"] != key(program)
        or last["revision"] != loads(_artifact(root, "revisions.json"))["active_turn"]
        or last["turn"] != record["turns"]
    ):
        raise ValueError("stale review")
    variants = record.get("review_variants", False)
    expected = review_settings(public["parameters"], variants)
    previous = 0
    for review_record in rounds:
        turn = review_record["turn"]
        if type(turn) is not int or not previous < turn <= record["turns"]:
            raise ValueError("invalid review sequence")
        previous = turn
        folder = Path(f"turn-{turn}")
        final = turn == record["turns"]
        samples = review_record["samples"] if variants else [review_record]
        status = "no_issue_observed" if final else "suspected"
        if (
            review_record != loads(_artifact(root, folder / "review.json"))
            or review_record["status"] != status
            or not 1 <= len(samples) <= len(expected)
            or (final and len(samples) != len(expected))
        ):
            raise ValueError("incomplete review")
        for index, item in enumerate(samples):
            if key(item["values"]) != key(expected[index]):
                raise ValueError("wrong review setting")
            verdict = status if index == len(samples) - 1 else "no_issue_observed"
            _confirmed_sample(root, review_folder(folder, index), item, verdict)
    return _geometry(last)


def _confirmed_sample(root, folder, last, verdict):
    if (
        last["status"] != verdict
        or last["decision"]["verdict"] != verdict
        or last["calls"] != len(last["views"])
        or not 1 <= len(last["views"]) <= 2
        or (verdict == "no_issue_observed" and last["views"][0]["status"] != "sampled")
        or last["views"][0]["camera"] != {"preset": "full"}
    ):
        raise ValueError("stale review")
    step = _artifact(root, folder / "preview/part.step", 32 * 1024**2)
    if (
        sha256(step).hexdigest() != last["step_sha256"]
        or sha256(stable_step(step)).hexdigest() != last["geometry_sha256"]
    ):
        raise ValueError("changed reviewed geometry")
    reports = []
    for i, view in enumerate(last["views"]):
        report = loads(_artifact(root, folder / f"view-{i}.json", 65536))
        reports.append(report)
        if (
            key(report) != view["report_id"]
            or report["step_sha256"] != last["step_sha256"]
            or report["camera"] != view["camera"]
            or report["status"] != view["status"]
            or report["png_sha256"] != view["png_sha256"]
            or sha256(
                _artifact(root, folder / f"view-{i}.png", 8 * 1024**2)
            ).hexdigest()
            != view["png_sha256"]
        ):
            raise ValueError("changed review evidence")
    validate_reply(last["decision"], {"images": reports})
