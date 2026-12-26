"""Read-only production ZIP consistency checks. No extraction or geometry execution."""

import csv
import io
import re
import stat
import zipfile
import zlib
from hashlib import sha256

from data_gen.strict import key, loads

from . import qualification
from .production_metadata import HOLD
from .vehicle_checks import require

MANIFEST = "SHA256SUMS"
EVIDENCE = {
    "holdout": ("holdout", "Benchmark/benchmark.json"),
    "port_search": ("port_search", "PortSearch/search.json"),
    "port_transfer": ("port_transfer", "PortSearch/transfer.json"),
    "false_clear": ("false_clears", "Benchmark/misses.json"),
    "investigation": ("investigations", "investigations.json"),
    "challenges": ("challenges", "challenges.json"),
    "external_evidence": ("external_evidence", "qualification.json"),
    "plate_pilot": ("plate_pilot", "PlatePilot/pilot.json"),
    "plate_depth": ("plate_depth", "PlatePilot/depth.json"),
}


def hashes(archive):
    entries = archive.infolist()
    require(
        1 < len(entries) <= 4096 and sum(i.file_size for i in entries) <= 1024**3,
        "unsupported package size",
    )
    names = set()
    for info in entries:
        name = info.filename
        require(
            info.orig_filename == name
            and len(name) <= 240
            and re.fullmatch(r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*", name)
            and not {".", ".."}.intersection(name.split("/"))
            and name not in names
            and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG)
            and info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            and not info.flag_bits & 1
            and info.file_size <= 64 * 1024**2,
            "unsupported or duplicate entry",
        )
        names.add(name)
    require(
        MANIFEST in names and archive.getinfo(MANIFEST).file_size <= 2**20,
        "missing or oversized manifest",
    )
    expected = {}
    for line in archive.read(MANIFEST).decode("ascii").splitlines():
        digest, sep, name = line.partition("  ")
        require(
            sep and re.fullmatch("[a-f0-9]{64}", digest) and name not in expected,
            "invalid manifest",
        )
        expected[name] = digest
    require(set(expected) == names - {MANIFEST}, "incomplete manifest")
    for name, digest in expected.items():
        with archive.open(name) as stream:
            actual = sha256()
            for chunk in iter(lambda: stream.read(1024**2), b""):
                actual.update(chunk)
        require(actual.hexdigest() == digest, "changed payload")
    return expected


def hold(record):
    require(
        record["release"] == "HOLD" and record["manufacturing_qualified"] is False,
        "unexpected release status",
    )


def check_steps(files, read):
    steps = {name: h for name, h in files.items() if name.endswith(".step")}
    require(
        steps and set(steps) == {n[:-5] for n in files if n.endswith(".step.json")},
        "missing STEP or sidecar",
    )
    for name, digest in steps.items():
        meta = read(name + ".json")
        hold(meta)
        if "/Concept/" in name or name.startswith("PlatePilot/"):
            require(meta["promoted"] is False, "unexpected promotion")
        if name.endswith("/assembly.step"):
            actual = meta["assembly_sha256"]
        elif "/Verification/" in name:
            actual = meta["installation"]["sha256"]
        elif name.endswith("-pmi.step"):
            actual = meta["step_sha256"]
        else:
            actual = meta["sha256"]
        require(digest == actual, "unbound STEP")
    return steps


def check_plates(files, pilot, depth):
    hold(pilot)
    hold(depth)
    require(set(pilot["designs"]) == {"Compact", "High-load"}, "missing plate designs")
    members = {}
    for label, design in pilot["designs"].items():
        base = "PlatePilot/" + label + "/"
        source = files[label + "/plate.step"]
        require(design["request"]["sha256"] == source, "wrong pilot reference")
        for case in design["cases"]:
            name = case["stem"]
            digest = files[base + name + ".step"]
            require(
                digest == case["sha256"] and (label, name) not in members,
                "wrong plate sample",
            )
            members[label, name] = [source, digest]
            if "correction" in case:
                recut = case["correction"]
                require(
                    recut["input_sha256"] == digest
                    and recut["sha256"] == files[base + recut["file"]],
                    "wrong recut",
                )
        for batch in design["batches"]:
            require(("encoder" in batch) == pilot["features"], "wrong encoder status")
            if pilot["features"]:
                require(
                    files[base + batch["maps"]] == batch["maps_sha256"]
                    and all(
                        files[base + r["overlay"]] == r["sha256"]
                        for r in batch["encoder"]
                    ),
                    "changed encoder evidence",
                )
        for views in [design["reference"], *[c["views"] for c in design["cases"]]]:
            for view in views.values():
                require(
                    files[base + view["image"]] == view["sha256"], "changed plate view"
                )
    require(len(members) == len(depth["rows"]) == 26, "wrong plate count")
    for row in depth["rows"]:
        pair = members.pop((row["design"], row["stem"]))
        if "section" in row:
            section = row["section"]
            require(
                section["step_sha256"] == pair
                and section["png_sha256"]
                == files["PlatePilot/" + row["design"] + "/" + section["image"]],
                "changed depth evidence",
            )


def verify(archive):
    files = hashes(archive)

    def read(name):
        require(
            name in files and archive.getinfo(name).file_size <= 4_000_000,
            "missing or oversized record",
        )
        return loads(archive.read(name))

    index = read("metadata.json")
    reviews = read("reviews.json")
    hold(index)
    hold(reviews)
    require(
        index["schema"] == "hexera/production/1"
        and reviews["schema"] == "hexera/panel/1"
        and index["reviews"] == "reviews.json"
        and index["visual_status"] == read("visual.json")["status"]
        and index["study_id"] == read("engineering.json")["study_id"],
        "wrong review",
    )
    steps = check_steps(files, read)
    require(
        len({r["sha256"] for r in index["verification"]})
        == len(index["verification"])
        == 12
        and all(steps[r["cad"]] == r["sha256"] for r in index["verification"]),
        "invalid verification cases",
    )
    for field, (pointer, name) in EVIDENCE.items():
        require(
            index[pointer] == name and reviews[field + "_id"] == key(read(name)),
            "unbound review evidence",
        )
    depth = read("PlatePilot/depth.json")
    pilot = read("PlatePilot/pilot.json")
    require(
        depth["pilot_id"] == reviews["plate_pilot_id"]
        and pilot["features"] == (index["visual_status"] == "reviewed"),
        "wrong depth study",
    )
    check_plates(files, pilot, depth)
    findings = reviews["findings"]
    for name in ("findings.csv", "qualification.csv", "index.html"):
        require(archive.getinfo(name).file_size <= 4_000_000, "oversized report")
    rows = list(csv.DictReader(io.StringIO(archive.read("findings.csv").decode())))
    require(
        rows == findings
        and findings
        and all(
            r["severity"] == "HOLD"
            and r["evidence"] in files
            and (
                r["step_sha256"] in steps.values()
                or (
                    r["step_sha256"] == ""
                    and r["assembly"] == "Benchmark"
                    and r["evidence"] == "Benchmark/misses.json"
                    and r["component"] == "held-out bore fixtures"
                )
            )
            for r in findings
        ),
        "changed findings",
    )
    plan = read("qualification.json")
    hold(plan)
    require(
        plan["findings_id"] == key(findings)
        and plan["study_id"] == index["study_id"]
        and plan["independent_reviews_completed"]
        == plan["physical_tests_completed"]
        == 0,
        "unbound qualification plan",
    )
    require(set(index["designs"]) == {"Compact", "High-load"}, "unexpected designs")
    tasks = []
    for label in ("Compact", "High-load"):
        d = index["designs"][label]
        require(
            d["cad"] == label + "/assembly.step" and steps[d["cad"]] == d["sha256"],
            "wrong nominal",
        )
        probe = read(d["shaft_overlap_check"])
        hold(probe)
        require(
            key(probe) == reviews["roles"]["assembly"][label]["taper_probe_id"]
            and probe["step_sha256"] == steps[d["seating_experiment"]]
            and probe["taper_id"] == key(read(d["seating_experiment"] + ".json")),
            "wrong taper evidence",
        )
        for revision, field in [
            ("nominal", "cad"),
            ("service concept", "unapproved_concept"),
            ("taper study", "seating_experiment"),
        ]:
            for row in qualification.requests(
                label, revision, steps[d[field]], d["load"]
            ):
                row["cad"] = d[field]
                row["id"] = key(row)
                tasks.append(row)
    require(plan["requests"] == tasks, "changed qualification requests")
    worksheet = list(
        csv.DictReader(io.StringIO(archive.read("qualification.csv").decode()))
    )
    require(len(worksheet) == len(tasks), "wrong worksheet length")
    fields = {
        "id",
        "design",
        "revision",
        "step_sha256",
        "category",
        "request",
        "maximum_deg",
        "status",
        "release",
    }
    blank = {
        "reviewer",
        "instrument_or_protocol",
        "uncertainty",
        "evidence_reference",
        "disposition",
    }
    for form, task in zip(worksheet, tasks, strict=True):
        require(
            set(form) == fields | blank
            and all(
                form[k] == ("" if task[k] is None else str(task[k])) for k in fields
            )
            and not any(form[k] for k in blank),
            "changed qualification worksheet",
        )
    links = re.findall(r'(?:href|src)="([^"]+)"', archive.read("index.html").decode())
    require(links and all(n in files for n in links), "missing dashboard target")
    return {
        **HOLD,
        "status": "consistent",
        "steps": len(steps),
        "payloads": len(files),
        "links": len(links),
        "findings": len(findings),
        "requests": len(tasks),
        "visual_status": index["visual_status"],
        "scope": "Internal package consistency only. No geometry replay or manufacturing approval.",
    }


def run(path, expected=None):
    require(
        path.is_file() and 0 < path.stat().st_size <= 256 * 1024**2,
        "unsupported archive",
    )
    with path.open("rb") as stream:
        digest = sha256()
        for chunk in iter(lambda: stream.read(1024**2), b""):
            digest.update(chunk)
        actual = digest.hexdigest()
        require(expected is None or actual == expected, "unexpected package hash")
        stream.seek(0)
        try:
            with zipfile.ZipFile(stream) as archive:
                return {
                    **verify(archive),
                    "sha256": actual,
                    "matched_expected_hash": expected is not None,
                }
        except (
            zipfile.BadZipFile,
            zlib.error,
            EOFError,
            csv.Error,
            RecursionError,
        ) as exc:
            raise ValueError("invalid review archive") from exc
