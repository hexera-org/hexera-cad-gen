"""Bounded, public-only visual review of a freshly rebuilt nominal STEP."""

import subprocess
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import author, privacy
from ..recheck import stable_step
from ..run import write
from ..strict import key, loads
from . import viewport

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


class Reviewer:
    """Freeze a trusted operator-provided adapter, never an author-supplied path."""

    def __init__(self, script, task, author_argv):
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
            images.append(image)
            request = {
                "instructions": INSTRUCTIONS,
                "brief": public["brief"],
                "parameters": public["parameters"],
                "spec": {"bounds": public["bounds"], "values": record["values"]},
                "images": images,
                "can_request_view": index == 0,
            }
            privacy.check_request("reviewer", request)
            record["views"][-1]["request_id"] = key(request)
            record["calls"] += 1
            reply = reviewer(deepcopy(request))
            if index == 0 and isinstance(reply, dict) and set(reply) == {"camera"}:
                options = viewport.camera(reply["camera"])
                if "direction" not in options or "extended" in options:
                    return None
                continue
            result = verdict(reply, images)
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


def confirmed(root, record, program, values):
    """Check the approved review's private artifacts before opening hidden checks."""
    last = record["reviews"][-1]
    folder = root / f"turn-{record['turns']}"
    if (
        last["status"] != "no_issue_observed"
        or last["program_id"] != key(program)
        or last["values"] != values
        or last["revision"]
        != loads((root / "revisions.json").read_bytes())["active_turn"]
        or last != loads((folder / "review.json").read_bytes())
        or last["turn"] != record["turns"]
        or last["decision"] != {"verdict": "no_issue_observed"}
        or not 1 <= len(last["views"]) <= 2
        or last["views"][0]["status"] != "sampled"
        or last["views"][0]["camera"] != {"preset": "full"}
    ):
        raise ValueError("stale review")
    folder = folder / "review"
    step = (folder / "preview/part.step").read_bytes()
    if (
        sha256(step).hexdigest() != last["step_sha256"]
        or sha256(stable_step(step)).hexdigest() != last["geometry_sha256"]
    ):
        raise ValueError("changed reviewed geometry")
    for i, view in enumerate(last["views"]):
        report = loads((folder / f"view-{i}.json").read_bytes())
        if (
            key(report) != view["report_id"]
            or report["step_sha256"] != last["step_sha256"]
            or report["camera"] != view["camera"]
            or report["status"] != view["status"]
            or report["png_sha256"] != view["png_sha256"]
            or sha256((folder / f"view-{i}.png").read_bytes()).hexdigest()
            != view["png_sha256"]
        ):
            raise ValueError("changed review evidence")
    return last["geometry_sha256"]
