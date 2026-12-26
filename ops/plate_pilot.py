"""Reference-guided visual triage and bounded CAD recovery on quarantined copies."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, critic, fit, thread
from data_gen.strict import key

from . import assembly_vision as av
from . import patch_review as patches
from .production_metadata import HOLD, write
from .strength_study import read
from .vehicle_checks import require

SCOPE = (
    "Injected plate trial, not a product or manufacturing instruction. No promotion."
)
MODES = ("middle", "sweep")


def save_or_check(path, raw, verify):
    if verify:
        require(
            critic._artifact(path.parent, path.name) == raw, "changed pilot artifact"
        )
    else:
        path.write_bytes(raw)


def export(work, dest, name, record, source, verify):
    raw = critic._artifact(work, name)
    require(attachment.digest(raw) == record["sha256"], "wrong trial solid")
    save_or_check(dest / name, raw, verify)
    meta = {
        **HOLD,
        "scope": SCOPE,
        "source_sha256": source,
        "units": "mm",
        "promoted": False,
        **record,
    }
    save_or_check(dest / (name + ".json"), attachment.encode(meta), verify)


def blocked(gauges):
    verdicts = [fit.verdict(g, 0) for g in gauges]
    require(
        len(verdicts) in (4, 6) and set(verdicts) <= {"clear", "interference"},
        "incomplete station measurements",
    )
    return [i for i, v in enumerate(verdicts) if v == "interference"]


def proposal(center, points, width):
    if center is None:
        return None
    x, y = center
    xy = [(x - 140) * width / 280, (140 - y) * width / 280]
    distances = [math.dist(xy, p) for p in points]
    # Half a patch diagonal plus the original bore radius. This is a search
    # radius, not a claim that the patch center is inside a defect.
    if min(distances) > 2.25 + math.sqrt(2) * patches.PATCH * width / 560:
        return None
    return distances.index(min(distances))


def assess_cut(row):
    remaining = blocked(row["gauges"])
    delta = row["delta"]
    if delta["status"] != "pass":
        return "unverified comparison"
    if remaining:
        return "rejected: obstruction remains"
    if (
        delta["symmetric_difference_mm3"]
        or delta["added"]["volume_mm3"]
        or delta["removed"]["volume_mm3"]
    ):
        return "rejected: changed material remains"
    return "nominal geometry recovered"


def trials(folder, source, request, files, verify, progress):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "source.step").write_bytes(source)
        data = thread._worker(work, "cad.plate_trials_worker", request, "pilot.json")
        points = data["stations_mm"]
        width = data["field_mm"]
        cases = data["cases"]
        require(
            not blocked(data["reference_gauges"]) and len(cases) == 2 * len(points) + 3,
            "invalid reference plate",
        )
        for case in cases:
            export(
                work, folder, case["stem"] + ".step", case, request["sha256"], verify
            )
        for views in [data["reference"], *[c["views"] for c in cases]]:
            for view in views.values():
                raw = critic._artifact(work, view["image"])
                require(attachment.digest(raw) == view["sha256"], "unbound section")
                save_or_check(folder / view["image"], raw, verify)
    # Order by content, never injection site. Model and baseline get identical
    # image arrays. Do not read mutation labels until both view modes close.
    ordered = sorted(cases, key=lambda c: c["sha256"])
    data["batches"] = []
    methods = ["pixel"] if files is None else ["pixel", "encoder"]
    centers = [(140 + x * 280 / width, 140 - y * 280 / width) for x, y in points]
    for mode in MODES:
        if progress:
            progress(f"{folder.name} plate patch inspection: {mode}")

        def image(views, mode=mode):
            return av.pixels(critic._artifact(folder, views[mode]["image"]))

        ref = image(data["reference"])
        for start in range(0, len(cases), 3):
            group = ordered[start : start + 3]
            batch = patches.compare(
                folder,
                f"{mode}-{start}",
                ref,
                [image(c["views"]) for c in group],
                files,
                verify=verify,
                centers=centers,
            )
            data["batches"].append(
                {"mode": mode, "order": [c["sha256"] for c in group], **batch}
            )
            for i, case in enumerate(group):
                case.setdefault("predictions", {})[mode] = {
                    m: {
                        **batch[m][i],
                        "station": proposal(batch[m][i]["center_px"], points, width),
                    }
                    for m in methods
                }
    repairs = []
    for case in cases:
        edits = case["edits"]
        failures = blocked(case["gauges"])
        delta = case["delta"]
        require(
            delta["status"] == "pass"
            and bool(delta["symmetric_difference_mm3"]) == bool(edits)
            and failures == sorted(i for i, k in edits if k != "overcut")
            and bool(delta["removed"]["volume_mm3"])
            == any(k == "overcut" for _, k in edits),
            "unconfirmed plate mutation",
        )
        case["blocked_stations"] = failures
        # Require two different ranking algorithms to agree. They share the
        # same image and neither can authorize recutting without a solid clash.
        votes = case["predictions"]["sweep"]
        ranked = {v["neighborhood"]["station"] for v in votes.values()}
        predicted = (
            next(iter(ranked)) if len(ranked) == 1 and files is not None else None
        )
        case["proposed_station"] = predicted
        if not delta["symmetric_difference_mm3"]:
            case["outcome"] = "unchanged control"
        elif delta["removed"]["volume_mm3"]:
            case["outcome"] = "veto: missing material"
        elif files is None:
            case["outcome"] = "veto: encoder unavailable"
        elif predicted is None or predicted not in failures:
            case["outcome"] = "veto: no gauge-confirmed proposal"
        else:
            repairs.append((case, predicted))
    for start in range(0, len(repairs), 6):
        recut(folder, source, request, repairs[start : start + 6], verify, start)
    return data


def recut(folder, source, request, repairs, verify, start):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "source.step").write_bytes(source)
        items = []
        for j, (case, station) in enumerate(repairs):
            (work / f"check-{j}.step").write_bytes(
                critic._artifact(folder, case["stem"] + ".step")
            )
            items.append({"station": station, "sha256": case["sha256"]})
        req = {**request, "corrections": items}
        result = thread._worker(work, "cad.plate_trials_worker", req, "pilot.json")
        for j, ((case, station), measured) in enumerate(
            zip(repairs, result["results"], strict=True)
        ):
            name = f"recut-{j}.step"
            case["outcome"] = assess_cut(measured)
            filename = f"recut-{start + j:02}.step"
            record = {
                **measured,
                "station": station,
                "input_sha256": case["sha256"],
                "outcome": case["outcome"],
                "file": filename,
            }
            (work / name).rename(work / filename)
            export(work, folder, filename, record, request["sha256"], verify)
            case["correction"] = record


def summary(cases, methods):
    single = [c for c in cases if len(c["edits"]) == 1]
    controls = [c for c in cases if not c["edits"]]
    scores = {}
    for mode in MODES:
        scores[mode] = {}
        for method in methods:

            def decision(c, mode=mode, method=method):
                return c["predictions"][mode][method]

            scores[mode][method] = {
                "localized": sum(
                    decision(c)["station"] == c["edits"][0][0] for c in single
                ),
                "ranked": sum(
                    decision(c)["neighborhood"]["station"] == c["edits"][0][0]
                    for c in single
                ),
                "no_signal": sum(decision(c)["center_px"] is None for c in single),
                "false_alarms": sum(
                    decision(c)["center_px"] is not None for c in controls
                ),
            }
    return {
        "single": len(single),
        "controls": len(controls),
        "multi": len(cases) - len(single) - len(controls),
        "scores": scores,
        "attempted": sum("correction" in c for c in cases),
        "recovered": sum(c["outcome"] == "nominal geometry recovered" for c in cases),
        "vetoed": sum(c["outcome"].startswith("veto") for c in cases),
        "rejected": sum(c["outcome"].startswith("rejected") for c in cases),
    }


def run(package, visual, progress=None, *, verify=False):
    folder = package / "PlatePilot"
    if not verify:
        folder.mkdir(mode=0o700)
    features = visual["status"] == "reviewed"
    files = None
    if features:
        files = [] if verify else av.lv.weights(av.snapshot())
    report = {
        "schema": "hexera/plate-pilot/1",
        "scope": SCOPE,
        **HOLD,
        "features": features,
        "identity": patches.identity(),
        "designs": {},
    }
    require(
        report["identity"]["base_worker"] == visual["worker"], "changed vision worker"
    )
    inputs = read(package, "inputs.json")
    for family, label in av.FAMILIES.items():
        sub = folder / label
        if not verify:
            sub.mkdir(mode=0o700)
        source = critic._artifact(package / label, "plate.step")
        digest = attachment.digest(source)
        require(
            digest == visual["cases"][family]["members"]["plate"]["sha256"],
            "changed plate",
        )
        d = inputs[family]
        profile = [d["dimensions"]["holes"], d["load"][3] / 2, d["plate"]]
        require(d["phase"] == 180 / profile[0], "wrong pattern phase")
        req = {"profile": profile, "sha256": digest}
        report["designs"][label] = {
            "request": req,
            **trials(sub, source, req, files, verify, progress),
        }
    cases = [c for d in report["designs"].values() for c in d["cases"]]
    report["summary"] = {
        split: summary(
            [c for c in cases if c["split"] == split],
            ["pixel", "encoder"] if features else ["pixel"],
        )
        for split in ("initial", "transfer")
    }
    if verify:
        require(key(report) == key(read(folder, "pilot.json")), "changed plate pilot")
    else:
        write(folder / "pilot.json", report)
    return report
