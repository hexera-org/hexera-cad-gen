"""Private, replay-gated cross-session retrieval. Never a source of CAD programs."""

import math
import sqlite3
import subprocess
from collections import Counter
from contextlib import contextmanager
from itertools import combinations, islice
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ..isolation import ENV, kernel
from ..strict import key, loads
from . import (
    attachment,
    competition,
    critic,
    edits,
    fingerprints,
    finishing,
    history,
    session,
)

VERSION = "data-gen/corpus/1"
MAX_NEIGHBORS = 8
MAX_PAIRS = 16
MAX_ALIGNMENTS = 64
RADIUS = math.log(1.08)

SCHEMA = """
CREATE TABLE metadata(version TEXT PRIMARY KEY);
CREATE TABLE designs(
    id TEXT PRIMARY KEY, release TEXT NOT NULL, evidence TEXT NOT NULL,
    topology TEXT NOT NULL, architecture TEXT NOT NULL, handles INTEGER NOT NULL,
    curved INTEGER NOT NULL, disposition TEXT NOT NULL, report BLOB NOT NULL
);
CREATE INDEX structures ON designs(topology,architecture);
CREATE INDEX programs ON designs(architecture);
CREATE INDEX bins ON designs(disposition,curved,handles);
CREATE TABLE solids(digest TEXT PRIMARY KEY, step BLOB NOT NULL);
CREATE TABLE settings(
    id INTEGER PRIMARY KEY, design TEXT NOT NULL REFERENCES designs(id),
    ordinal INTEGER NOT NULL, digest TEXT NOT NULL REFERENCES solids(digest),
    volume REAL NOT NULL, area REAL NOT NULL, low REAL NOT NULL, mid REAL NOT NULL, high REAL NOT NULL,
    UNIQUE(design,ordinal)
);
CREATE INDEX geometry ON settings(digest);
CREATE VIRTUAL TABLE space USING rtree(id,a0,a1,b0,b1,c0,c1,d0,d1);
"""


@contextmanager
def database(root, *, create=False, write=False):
    if root.is_symlink():
        raise ValueError("unsafe corpus directory")
    if create:
        root.mkdir(mode=0o700)
    path = root / "corpus.sqlite3"
    if not root.is_dir() or root.stat().st_mode & 0o077 or path.is_symlink():
        raise ValueError("expected a private corpus directory")
    mode = "rwc" if create else "rw" if write else "ro"
    db = sqlite3.connect(
        path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=30
    )
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        if create:
            db.executescript("BEGIN IMMEDIATE;" + SCHEMA)
            db.execute("INSERT INTO metadata VALUES (?)", (VERSION,))
        else:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if [r[0] for r in db.execute("SELECT version FROM metadata LIMIT 2")] != [
            VERSION
        ]:
            raise ValueError("unsupported corpus")
        yield db
        db.commit()
    finally:
        db.close()


def _json(folder, name):
    path = folder / name
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > attachment.LIMIT
    ):
        raise ValueError("missing or oversized session evidence")
    return loads(path.read_bytes())


def _verify(folder):
    """Re-adjudicate a session, including private checks, before admitting geometry."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("expected one design session")
    result = _json(folder, "result.json")
    task = _json(folder, "task.json")
    submission = _json(folder, "submission.json")
    evidence = _json(folder, "evidence.json")
    if not all(isinstance(x, dict) for x in (result, task, submission, evidence)):
        raise ValueError("expected session records")
    public = task["public"]
    program = submission["program"]
    expected, spec = session.validate(task)
    # Persisted JSON sorts object keys; keep original generation order, but
    # first prove every setting occurs exactly once and nominal is first.
    grid = [r["values"] for r in evidence["grid"]]
    if (
        result["status"] != "passed_checks"
        or result["history_verified"] is not True
        or result["evaluation_id"] != key(task)
        or result["checked"] != len(expected)
        or len(grid) != len(expected)
        or set(map(key, grid)) != set(map(key, expected))
        or key(grid[0]) != key(expected[0])
        or result["program_id"] != key(program)
        or submission != {"program": program, "language": session.VERSION, **public}
        or key(evidence) != result["evidence_id"]
        or evidence["revision_id"] != key(_json(folder, "revisions.json"))
        or evidence.get("origin_id") != result.get("origin_id")
    ):
        raise ValueError("not a complete passing session")
    if "origin_id" in result:
        origin = _json(folder, "origin.json")
        if (
            key(origin) != result["origin_id"]
            or origin["task_id"] != key(task)
            or origin["checks_id"] != key(task["private"])
            or origin["brief_id"] != key(public)
        ):
            raise ValueError("invalid goal evidence")
        # Challenge rows follow the original axis insertion order. JSON on
        # disk is sorted, so rebuild that order from the bound transcript.
        challenges = _json(folder, "parameter-challenges.json")
        names = list(dict.fromkeys(row["parameter"] for row in challenges))
        if (
            set(names) != public["parameters"].keys()
            or not 1 <= len(names) <= 3
            or any(len(a) != 2 for a in public["parameters"].values())
        ):
            raise ValueError("incomplete challenge axes")
        grid = [{name: values[name] for name in names} for values in grid]
    # External blind evaluations use the expanded, canonical grid and the
    # same gauge sensitivity test, without claiming a model-generated origin.
    challenged = "parameter_challenges_id" in evidence and "origin_id" not in result
    if challenged and (
        grid != expected
        or key(_json(folder, "parameter-challenges.json"))
        != evidence["parameter_challenges_id"]
    ):
        raise ValueError("changed external challenge evidence")
    if (
        evidence["edit_checks_id"] is not None
        and key(_json(folder, "edit-checks.json")) != evidence["edit_checks_id"]
    ):
        raise ValueError("changed edit checks")
    if (
        attachment.digest(edits._step(folder / "model.step.json"))
        != evidence["sidecar_sha256"]
    ):
        raise ValueError("changed or missing release companion")
    candidate = competition._read(folder, result, grid)
    for i, row in enumerate(evidence["grid"]):
        case = folder / f"check-{i}"
        if case.is_symlink():
            raise ValueError("unsafe verification path")
        report = _json(case, "report.json")
        if (
            key(report) != row["report_id"]
            or key(_json(case, "case.json")) != row["case_id"]
        ):
            raise ValueError("changed verification inputs or results")
        finish = report["checks"].get("edge_finish", {})
        if "stages" in finish:
            finishing.confirm_artifacts(case, finish)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        repair_check = None
        reviewed_geometry = None
        variant_review_id = None
        if result.get("review_variants"):
            variant_review_id = key(result["reviews"])
        if evidence.get("variant_review_id") != variant_review_id:
            raise ValueError("changed variant review")
        if "reviews" in result:
            reviewed_geometry = critic.confirmed(folder, result, program, public)
        guarded = "repair_scope" in result and len(result.get("reviews", [])) > 1
        if guarded != ("repair_audit_id" in evidence) or guarded != (
            "repair_audit_id" in result
        ):
            raise ValueError("missing repair audit binding")
        if guarded:
            if critic.audit_id(folder, evidence["grid"]) != evidence["repair_audit_id"]:
                raise ValueError("changed review or repair evidence")
            repair_check = critic.RepairScope(result["repair_scope"]).bind(
                folder, result["reviews"][0], public, output=work
            )
        replay = session.evaluate(
            program,
            grid,
            spec,
            work,
            public=public,
            revision_id=evidence["revision_id"],
            origin_id=result.get("origin_id"),
            challenge_edits=challenged,
            reviewed_geometry=reviewed_geometry,
            variant_review_id=variant_review_id,
            repair_check=repair_check,
        )
        if replay["status"] != "passed_checks" or any(
            result[k] != v for k, v in replay.items()
        ):
            raise ValueError("session re-evaluation mismatch")
        record = history.recover(work / "model.step")["history"]
    return result, record, candidate


def _alignment(left, right, first, second):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "left.step").write_bytes(left)
        (work / "right.step").write_bytes(right)
        subprocess.run(
            kernel(work, "cad.alignment"),
            env=ENV,
            timeout=30,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result = _json(work, "result.json")
    best = result["best"]
    edits._validate(best, edits.policy({}))
    rotation = np.array(best["rotation"])
    scale = best["scale"]
    if (
        best["status"] != "pass"
        or not 1 <= result["attempts"] <= 6
        or not 0 <= result["failed"] < result["attempts"]
        or not scale > 0
        or not (
            math.isclose(scale, 1, rel_tol=1e-10)
            or math.isclose(scale**3, first / second, rel_tol=1e-8)
        )
        or len(best["translation_mm"]) != 3
        or not all(map(math.isfinite, best["translation_mm"]))
        or rotation.shape != (3, 3)
        or not np.allclose(rotation.T @ rotation, np.eye(3), rtol=0, atol=1e-8)
        or not math.isclose(np.linalg.det(rotation), 1, abs_tol=1e-8)
        or not math.isclose(best["before_mm3"], first, rel_tol=1e-7)
        or not math.isclose(best["after_mm3"], second * scale**3, rel_tol=1e-7)
        or not math.isclose(
            best["iou"],
            best["common_mm3"]
            / (best["common_mm3"] + best["symmetric_difference_mm3"]),
        )
    ):
        raise ValueError("invalid alignment evidence")
    return {
        k: best[k]
        for k in (
            "iou",
            "scale",
            "rotation",
            "translation_mm",
            "symmetric_difference_mm3",
        )
    } | {k: result[k] for k in ("attempts", "failed", "ambiguous_axes")}


def _nearby(db, point, *, exclude=""):
    # R-tree intersections round outward; order by exact double distance.
    bounds = tuple(x for v in point for x in (v - RADIUS, v + RADIUS))
    return db.execute(
        """SELECT s.*,max(abs(area-?),abs(low-?),abs(mid-?),abs(high-?)) AS distance
        FROM space r JOIN settings s ON r.id=s.id
        WHERE a1>=? AND a0<=? AND b1>=? AND b0<=? AND c1>=? AND c0<=? AND d1>=? AND d0<=?
        AND s.design<>?
        ORDER BY distance,s.id LIMIT ?""",
        (*point, *bounds, exclude, MAX_NEIGHBORS + 1),
    ).fetchall()


def _relation(metrics, distance):
    if metrics["symmetric_difference_mm3"] == 0 and distance < 1e-6:
        return "aligned_copy"
    if metrics["iou"] >= 0.99:
        return "near_overlap"
    if distance < 1e-6 or metrics["failed"] or metrics["ambiguous_axes"]:
        return "uncertain"
    return "different"


def _screen(db, candidate, points):
    grid = candidate[1]
    matches = []
    pending = []
    incomplete = False
    for i, point in enumerate(points):
        digest = grid[i]["step_sha256"]
        exact = db.execute(
            "SELECT design,ordinal FROM settings WHERE digest=? ORDER BY id LIMIT 1",
            (digest,),
        ).fetchone()
        if exact:
            _stored(db, digest)
            matches.append(
                {
                    "setting": i,
                    "design": exact["design"],
                    "other_setting": exact["ordinal"],
                    "relation": "same_step",
                    "iou": 1.0,
                }
            )
            continue
        rows = _nearby(db, point)
        incomplete |= len(rows) > MAX_NEIGHBORS
        for row in rows[:MAX_NEIGHBORS]:
            pending.append((row["distance"], i, row))
    pending.sort(key=lambda item: item[0])
    incomplete |= len(pending) > MAX_PAIRS
    for distance, i, row in pending[:MAX_PAIRS]:
        right = _stored(db, row["digest"])
        metrics = _alignment(
            competition._solid(candidate, i),
            right,
            candidate[2][i]["volume_mm3"],
            row["volume"],
        )
        matches.append(
            {
                "setting": i,
                "design": row["design"],
                "other_setting": row["ordinal"],
                "relation": _relation(metrics, distance),
                "distance": distance,
                **metrics,
            }
        )
    return matches, incomplete


def _stored(db, digest):
    row = db.execute("SELECT step FROM solids WHERE digest=?", (digest,)).fetchone()
    if row is None or attachment.digest(row[0]) != digest:
        raise ValueError("missing or corrupt stored solid")
    return row[0]


def initialize(root):
    with database(root, create=True):
        return {"schema": VERSION, "designs": 0}


def add(root, folder):
    result, record, candidate = _verify(folder)
    identity = record["design_id"]
    features = fingerprints.descriptors(record)
    points = [np.log(fingerprints.signature(row)).tolist() for row in candidate[2]]
    # The design ID does not encode dictionary ordering. A reordered grid
    # changes the annotated STEP bytes, but must not create another design.
    grid_id = key(sorted((key(r["values"]), r["step_sha256"]) for r in candidate[1]))
    # Serialize screen + insert so two simultaneous arrivals cannot both
    # miss one another. Never edit an existing accepted session in place.
    with database(root, write=True) as db:
        prior = db.execute(
            "SELECT release,report FROM designs WHERE id=?", (identity,)
        ).fetchone()
        if prior:
            stored = loads(prior["report"])
            if stored["grid_id"] != grid_id or stored["features"] != features:
                raise ValueError("changed geometry for existing design")
            for row in candidate[1]:
                _stored(db, row["step_sha256"])
            return {
                "inserted": False,
                "submitted_step_sha256": result["step_sha256"],
                **stored,
            }
        matches, incomplete = _screen(db, candidate, points)
        # Dimension-only variants can be nowhere near one another in the
        # metric index. A joint structural collision still warrants review.
        family = db.execute(
            "SELECT id FROM designs WHERE topology=? AND architecture=? ORDER BY rowid LIMIT 1",
            (features["topology"], features["architecture"]),
        ).fetchone()
        review = (
            family is not None
            or incomplete
            or any(r["relation"] != "different" for r in matches)
        )
        structural = db.execute(
            "SELECT count(*) FROM designs WHERE topology=?", (features["topology"],)
        ).fetchone()[0]
        disposition = "review" if review else "screened"
        report = {
            "design_id": identity,
            "grid_id": grid_id,
            "step_sha256": result["step_sha256"],
            "settings": len(points),
            "features": features,
            "disposition": disposition,
            "matches": matches,
            "truncated": incomplete,
            "prior_topology_hits": structural,
            "structural_review_against": family[0] if family else None,
            "novelty_established": False,
        }
        db.execute(
            "INSERT INTO designs VALUES (?,?,?,?,?,?,?,?,?)",
            (
                identity,
                result["step_sha256"],
                result["evidence_id"],
                features["topology"],
                features["architecture"],
                features["handles"],
                features["curved"],
                disposition,
                attachment.encode(report),
            ),
        )
        for i, point in enumerate(points):
            bare = competition._solid(candidate, i)
            digest = attachment.digest(bare)
            db.execute("INSERT OR IGNORE INTO solids VALUES (?,?)", (digest, bare))
            uid = db.execute(
                "INSERT INTO settings(design,ordinal,digest,volume,area,low,mid,high) VALUES (?,?,?,?,?,?,?,?)",
                (identity, i, digest, candidate[2][i]["volume_mm3"], *point),
            ).lastrowid
            db.execute(
                "INSERT INTO space VALUES (?,?,?,?,?,?,?,?,?)",
                (uid, *(x for v in point for x in (v, v))),
            )
    return {"inserted": True, **report}


def lookup(root, identity):
    with database(root) as db:
        row = db.execute(
            "SELECT report FROM designs WHERE id=?", (identity,)
        ).fetchone()
        if row is None:
            raise ValueError("unknown design")
        return loads(row[0])


def related(root, identity):
    with database(root) as db:
        query = db.execute(
            "SELECT topology,architecture FROM designs WHERE id=?", (identity,)
        ).fetchone()
        if query is None:
            raise ValueError("unknown design")
        rows = db.execute(
            """SELECT id,topology=? AS same_topology,architecture=? AS same_architecture,disposition
            FROM designs WHERE id<>? AND (topology=? OR architecture=?)
            ORDER BY same_topology DESC,same_architecture DESC,id LIMIT 33""",
            (*query, identity, *query),
        ).fetchall()
        return {
            "design_id": identity,
            "related": [dict(row) for row in rows[:32]],
            "truncated": len(rows) > 32,
        }


def neighbors(root, identity, setting):
    """Retrieve geometry candidates even when their operation graphs differ."""
    with database(root) as db:
        source = db.execute(
            "SELECT area,low,mid,high FROM settings WHERE design=? AND ordinal=?",
            (identity, setting),
        ).fetchone()
        if source is None:
            raise ValueError("unknown setting")
        rows = _nearby(db, tuple(source), exclude=identity)
        return {
            "design_id": identity,
            "setting": setting,
            "truncated": len(rows) > MAX_NEIGHBORS,
            "neighbors": [
                {
                    "design_id": r["design"],
                    "setting": r["ordinal"],
                    "distance": r["distance"],
                }
                for r in rows[:MAX_NEIGHBORS]
            ],
        }


def _grid(db, identity):
    design = db.execute("SELECT * FROM designs WHERE id=?", (identity,)).fetchone()
    if design is None:
        raise ValueError("unknown design")
    report = loads(design["report"])
    rows = db.execute(
        "SELECT * FROM settings WHERE design=? ORDER BY ordinal LIMIT 65", (identity,)
    ).fetchall()
    if (
        report["design_id"] != identity
        or not 1 <= len(rows) <= 64
        or report["settings"] != len(rows)
        or any(report["features"][k] != design[k] for k in ("topology", "architecture"))
    ):
        raise ValueError("inconsistent design report")
    for i, row in enumerate(rows):
        if (
            row["ordinal"] != i
            or row["volume"] <= 0
            or not all(
                math.isfinite(row[k]) for k in ("volume", "area", "low", "mid", "high")
            )
        ):
            raise ValueError("invalid stored setting")
        _stored(db, row["digest"])
    return design, rows


def _matching(pairs, allowed):
    """Maximum one-to-one coverage, including cases where greedy pairing fails."""
    edges = {}
    for p in pairs:
        if p["relation"] in allowed:
            edges.setdefault(p["left"], []).append(p["right"])
    owners = {}

    def assign(i, seen):
        for j in edges[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owners or assign(owners[j], seen):
                owners[j] = i
                return True
        return False

    for i in sorted(edges):
        assign(i, set())
    return sorted([i, j] for j, i in owners.items())


def compare(root, left, right):
    """Audit two sampled grids without mutating historical intake decisions."""
    with database(root) as db:
        return _compare(db, left, right)


def _compare(db, left, right):
    if left == right:
        raise ValueError("compare two different design IDs")
    pairs = []
    pending = []
    first, a = _grid(db, left)
    second, b = _grid(db, right)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            if x["digest"] == y["digest"]:
                pairs.append(
                    {"left": i, "right": j, "relation": "same_step", "iou": 1.0}
                )
            else:
                distance = max(abs(x[k] - y[k]) for k in ("area", "low", "mid", "high"))
                pending.append((distance, i, j))
    size = max(len(a), len(b))
    same = _matching(pairs, {"same_step"})
    # Complete digest coverage needs no speculative cross-alignments.
    if len(same) == size:
        pending.clear()
    pending.sort()
    for distance, i, j in pending[:MAX_ALIGNMENTS]:
        metrics = _alignment(
            _stored(db, a[i]["digest"]),
            _stored(db, b[j]["digest"]),
            a[i]["volume"],
            b[j]["volume"],
        )
        pairs.append(
            {
                "left": i,
                "right": j,
                "relation": _relation(metrics, distance),
                "distance": distance,
                **metrics,
            }
        )
    copies = {"same_step", "aligned_copy"}
    exact = _matching(pairs, copies)
    close = _matching(pairs, copies | {"near_overlap"})
    truncated = len(pending) > MAX_ALIGNMENTS
    if len(same) == size:
        relation = "same_step_grid"
    elif len(exact) == size:
        relation = "aligned_grid"
    elif truncated:
        relation = "incomplete"
    elif len(close) == size:
        relation = "near_grid"
    elif any(p["relation"] == "uncertain" for p in pairs):
        relation = "uncertain"
    elif close:
        relation = "partial_overlap"
    else:
        relation = "no_close_match"
    return {
        "left": left,
        "right": right,
        "settings": [len(a), len(b)],
        "same_topology": first["topology"] == second["topology"],
        "same_architecture": first["architecture"] == second["architecture"],
        "relation": relation,
        "copy_matching": exact,
        "close_matching": close,
        "pairs": pairs,
        "truncated": truncated,
        "novelty_established": False,
    }


def audit(root, pair_limit=8):
    """Count exact sampled grids; keep all other evidence pairwise."""
    if type(pair_limit) is not int or not 0 <= pair_limit <= 64:
        raise ValueError("expected a pair limit from 0 to 64")
    groups = {}
    settings = 0
    with database(root) as db:
        counts = db.execute("""SELECT count(*) AS designs,
            count(distinct topology) AS topology_signatures,
            count(distinct architecture) AS architecture_signatures FROM designs""").fetchone()
        for (identity,) in db.execute("SELECT id FROM designs ORDER BY id"):
            _, rows = _grid(db, identity)
            settings += len(rows)
            # Preserve multiplicity, not parameter names or traversal order.
            signature = key(sorted(r["digest"] for r in rows))
            groups.setdefault(signature, []).append(identity)
        if settings != db.execute("SELECT count(*) FROM settings").fetchone()[0]:
            raise ValueError("orphaned corpus settings")
        representatives = [ids[0] for ids in groups.values()]
        total = math.comb(len(representatives), 2)
        pairs = []
        for left, right in islice(combinations(representatives, 2), pair_limit):
            result = _compare(db, left, right)
            pairs.append(
                {
                    k: result[k]
                    for k in (
                        "left",
                        "right",
                        "relation",
                        "truncated",
                        "same_topology",
                        "same_architecture",
                    )
                }
            )
    return {
        "schema": "data-gen/diversity/1",
        **dict(counts),
        "settings": settings,
        "exact_grids": len(groups),
        "duplicate_designs": counts["designs"] - len(groups),
        "duplicate_groups": [
            {"representative": ids[0], "copies": ids[1:]}
            for ids in groups.values()
            if len(ids) > 1
        ],
        "representative_pairs": total,
        "compared_pairs": len(pairs),
        "unexamined_pairs": total - len(pairs),
        "unresolved_pairs": sum(
            p["relation"] in ("uncertain", "incomplete") for p in pairs
        ),
        "truncated": len(pairs) < total or any(p["truncated"] for p in pairs),
        "relations": dict(Counter(p["relation"] for p in pairs)),
        "pairs": pairs,
        "novelty_established": False,
    }


def _coverage(db):
    counts = {(h, c): 0 for h in range(3) for c in (0, 1)}
    for (
        handles,
        curved,
        total,
    ) in db.execute("""SELECT min(handles,2),curved,count(*) FROM designs
            WHERE disposition='screened' GROUP BY min(handles,2),curved"""):
        if (handles, curved) not in counts:
            raise ValueError("invalid coverage cell")
        counts[handles, curved] = total
    return counts


def stats(root):
    with database(root) as db:
        row = db.execute("""SELECT count(*) AS designs, count(distinct topology) AS topology_signatures,
            count(distinct architecture) AS architecture_signatures FROM designs""").fetchone()
        bins = _coverage(db)
        return {
            "schema": VERSION,
            **dict(row),
            "settings": db.execute("SELECT count(*) FROM settings").fetchone()[0],
            "screened": sum(bins.values()),
            "review": row["designs"] - sum(bins.values()),
            "coverage": [
                {"handles": str(h) if h < 2 else "2+", "curved": bool(c), "screened": n}
                for (h, c), n in bins.items()
            ],
            "novelty_established": False,
        }


def focus(root, goal):
    """Return two bounded integers only, never corpus text, prompts or counts."""
    with database(root) as db:
        counts = _coverage(db)
    if not sum(counts.values()):
        raise ValueError("no screened designs for exploration")
    return min(counts, key=lambda cell: (counts[cell], key([goal, cell])))


def direction(cell):
    if (
        type(cell) is not tuple
        or len(cell) != 2
        or any(type(i) is not int for i in cell)
        or cell[0] not in range(3)
        or cell[1] not in (0, 1)
    ):
        raise ValueError("invalid exploration cell")
    holes = (
        "no through passages",
        "one through passage",
        "two or more independent through passages",
    )[cell[0]]
    surfaces = ("planar surfaces only", "at least one functional curved surface")[
        cell[1]
    ]
    return f" When compatible with the goal, seek a function needing {holes} and {surfaces}. Do not add decorative features to meet this preference."
