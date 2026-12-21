"""Package existing engineering briefs and V20 assembly without solver dependencies."""

import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import author, responses
from ..cases import measurement_key, variants
from ..isolation import ENV, ROOT, kernel
from ..program import compile_steps
from ..recheck import stable_step
from ..run import attempt
from ..strict import loads
from . import sections
from .package import encode, publish, seal

ASSEMBLY = "data-gen/carrier/1"
PROGRAM = "data-gen/program/1"
BRIEFS = {
    path.stem: path
    for folder in ("briefs", "studio", "pilot")
    for path in sorted((ROOT / folder).glob("*.json"))
}
ALL_BRIEFS = tuple(sorted(BRIEFS.keys() | sections.CONFIGS.keys()))


def document(name):
    if not isinstance(name, str) or name not in ALL_BRIEFS:
        raise ValueError("unknown brief")
    if name in sections.CONFIGS:
        return sections.document(name)
    return loads(BRIEFS[name].read_bytes())


def inventory():
    docs = [document(name) for name in ALL_BRIEFS]
    return {
        "scope": "reference_recipes_not_generated_samples",
        "recipes": len(docs),
        "fixed": sum(not d["parameters"] for d in docs),
        "family_labels": len({d["family"] for d in docs}),
        "operation_counts": dict(Counter(len(d["program"]) for d in docs)),
        "declared_sources": dict(Counter(d["source"] for d in docs)),
    }


def quality_summary(files):
    grid = loads(files["verification.json"])["grid"]
    result = {
        "assignments": len(grid),
        "novelty_established": False,
        "manufacturing_qualified": False,
    }
    if "reference_overlap" not in grid[0]:
        return {**result, "reference_relation": "reference_program"}
    overlaps = [r["reference_overlap"] for r in grid]
    scores = [r["iou"] for r in overlaps]
    if all(r["added_mm3"] + r["removed_mm3"] <= 1e-6 for r in overlaps):
        relation = "same_solid_within_tolerance"
    elif min(scores) >= 0.99:
        relation = "near_reference_review"
    else:
        relation = "different_geometry_review"
    return {
        **result,
        "reference_relation": relation,
        "min_iou": min(scores),
        "max_iou": max(scores),
    }


class GridRejected(ValueError):
    """A demonstrated geometry failure, not an infrastructure or replay error."""

    def __init__(self, failures):
        super().__init__("CAD probe failed")
        self.failures = failures


def library(root, *, include_sections=False):
    root.mkdir(mode=0o700)
    parents = {}
    seen = set()
    grids = 0
    withheld = {}
    tested = 0
    for name in ALL_BRIEFS if include_sections else sorted(BRIEFS):
        doc = document(name)
        tested += len(list(variants({**doc, "edits": []})))
        try:
            files = program_files(name, doc["program"], audit=True)
        except GridRejected as exc:
            withheld[name] = exc.failures
            continue
        facts = loads(files["metadata.json"])["measured_step"]
        signature = measurement_key(facts)
        if signature in seen:
            raise ValueError("duplicate nominal geometry signature")
        seen.add(signature)
        grids += len(loads(files["verification.json"])["grid"])
        parents[name] = publish(root / name, files)
    summary = {
        "source": "reference_programs",
        "parents": parents,
        "grid_cases": grids,
        "tested_grid_cases": tested,
        "withheld": withheld,
        "complete_population": not withheld,
    }
    (root / "collection.json").write_bytes(encode(summary))
    return summary


def author_package(name, root, propose, identity):
    """Keep trial histories private. Rebuild the winning plan before export."""
    root.mkdir(mode=0o700)
    work = root / "attempts"

    def propose_steps(request):
        request["instructions"] = request["instructions"].replace(
            "Return ONLY a JSON array of",
            "Return a JSON object with program, an array of",
        )
        reply = propose(request)
        if not responses.conforms(reply, responses.schema("author")):
            raise ValueError("invalid proposal")
        return reply["program"]

    if not author.iterate(document(name), work, propose_steps, author=identity):
        raise ValueError("no accepted candidate")
    program = loads((work / "candidate.json").read_bytes())["program"]
    files = program_files(name, program)
    return {
        "quality": quality_summary(files),
        "design_id": publish(root / "accepted", files),
        "turns": len(loads((work / "history.json").read_bytes())),
    }


def proposal(name, path):
    if path is None:
        return document(name)["program"]
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("invalid proposal file")
    reply = loads(path.read_bytes())
    if not responses.conforms(reply, responses.schema("author")):
        raise ValueError("invalid proposal")
    return reply["program"]


def program_files(name, steps, *, audit=False):
    doc = document(name)
    if not responses.conforms({"program": steps}, responses.schema("author")):
        raise ValueError("invalid program")
    required = author.request_for(doc)["required_step_ids"]
    program = author.named_steps(steps, required)
    changed = program != author.named_steps(doc["program"], required)
    candidate = {**doc, "program": program, "source": "cad_program", "edits": []}
    cases = list(variants(candidate))
    job = {"family": doc["family"], "brief_id": name, "program": program}
    files = {}
    reports = []
    failures = []
    seen = set()
    with TemporaryDirectory() as temp:
        for case in cases:
            if changed:
                case["reference_steps"] = compile_steps(doc["program"], case["values"])
            result = attempt(case, Path(temp), 30)
            if result["status"] == "fail" and audit:
                failed = {
                    k: v for k, v in result["checks"].items() if v["status"] != "pass"
                }
                if not failed or any(v["status"] != "fail" for v in failed.values()):
                    raise ValueError("incomplete CAD evidence")
                failures.append({"values": case["values"], "checks": failed})
                continue
            if result["status"] != "pass":
                raise ValueError("CAD probe failed")
            signature = measurement_key(result["facts"])
            if signature in seen:
                raise ValueError("indistinguishable parameters")
            seen.add(signature)
            reports.append({"parameters": case["values"], **result})
            if case["kind"] == "nominal":
                files["model.step"] = stable_step(
                    (Path(temp) / case["id"] / "part.step").read_bytes()
                )
    if failures:
        raise GridRejected(failures)
    section = {}
    if name in sections.CONFIGS:
        section = {
            "section": sections.dimensions(name),
            "measured_section": sections.verify(name, reports[0]["facts"]),
        }
    files["design.json"] = encode(
        {**job, "recipe": PROGRAM, "parameters": doc["parameters"]}
    )
    files["metadata.json"] = encode(
        {
            "units": "mm",
            **section,
            "authored": doc["brief"],
            "requirements": doc["spec"],
            "measured_step": reports[0]["facts"],
            "measured_checks": reports[0]["checks"],
            "unknown": ["material", "process", "tolerances", "service_conditions"],
        }
    )
    files["verification.json"] = encode({"grid": reports})
    return seal(files, PROGRAM, job, "bounded_feature_program")


def check_carrier(od, stage):
    if (
        type(od) is not int
        or not 28 <= od <= 34
        or type(stage) is not int
        or stage not in range(4)
    ):
        raise ValueError("invalid carrier dimensions or stage")
    with TemporaryDirectory() as temp:
        work = Path(temp)
        (work / "job.json").write_bytes(encode({"od": od, "stage": stage}))
        subprocess.run(
            kernel(work, "cad.carrier"),
            env=ENV,
            timeout=60,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        report = loads((work / "report.json").read_bytes())
        files = {
            role + ".step": stable_step((work / role / "part.step").read_bytes())
            for role in ("housing", "cover", "shaft", "bearing")
        }
    return report, files


def assembly(od):
    report, files = check_carrier(od, 3)
    if not report["interfaces"]["accepted"]:
        raise ValueError("assembly fit rejected")
    job = {"family": "bearing_carrier", "od_mm": od}
    files["design.json"] = encode(
        {
            **job,
            "recipe": ASSEMBLY,
            "range_mm": [28, 34],
            "features": {
                role: [{k: s[k] for k in ("op", "id", "shape")} for s in row["trace"]]
                for role, row in report["components"].items()
            },
        }
    )
    files["metadata.json"] = encode(
        {
            "units": "mm",
            "frame": "Common XYZ, shaft axis +Z; housing mounting face Z=0",
            "authored_roles": {
                "housing": "Mounting flange, lubricated seat and cover pilots",
                "cover": "Bearing retainer with counterbored bolt pattern",
                "bearing": "Simplified bearing envelope, not internal race geometry",
                "shaft": "Journal through bearing bore",
            },
            "interfaces": [
                ["bearing", "housing", "radial seat"],
                ["shaft", "bearing", "journal"],
                ["cover", "housing", "pilot alignment"],
            ],
            "measured_fit": report["interfaces"],
            "measured_rims_xy_z_radius_mm": report["rims_xy_z_radius_mm"],
            "unknown": ["materials", "tolerances", "service_conditions"],
        }
    )
    files["verification.json"] = encode(report)
    return seal(files, ASSEMBLY, job, "coordinated_carrier")
