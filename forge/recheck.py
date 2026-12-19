"""Rebuild primary evidence in a clean kernel; do not trust a restamped label."""

import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from .isolation import ENV, kernel
from .run import write
from .strict import key, loads


def step_payload(blob):
    # The exporter timestamps FILE_NAME. Nothing else, including schema and
    # units in a restamped file, is allowed to differ on replay.
    header, marker, body = blob.partition(b"\nDATA;")
    header, count = re.subn(
        rb"(FILE_NAME\('Open CASCADE Shape Model',')\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d'",
        rb"\1'",
        header,
    )
    if count != 1 or not marker or not body:
        raise ValueError("missing STEP payload")
    return header, body


def verify_artifacts(cases, rows, read):
    """Replay without labels. Match STEP data and MSH bytes before using
    the reloaded results. Native non-reproducibility is a quarantine event.
    Worker interruptions are retained as censored, never regenerated successes.
    """

    def verify(pair):
        case, row = pair
        interrupted = (row.get("error") or {}).get("stage") == "worker"
        if interrupted and not row.get("step_sha256"):
            if (
                row.get("status") != "unverified"
                or row.get("mesh_outcome") != "worker_error"
            ):
                raise ValueError("worker interruption cannot be screened")
            return
        settings = row["experiment"]
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            write(
                work / "input.json",
                {
                    "case": {k: case[k] for k in ("steps", "spec", "values")},
                    "mesh_size": None if interrupted else settings["size_mm"],
                    "research": not interrupted and settings["selection"] == "research",
                },
            )
            try:
                subprocess.run(
                    kernel(work, "worker", "/work"),
                    env=ENV,
                    timeout=60,
                    check=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                replay = loads((work / "result.json").read_bytes())
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError(f"{row['id']}: remeasurement unavailable") from exc
            for field, name in [
                ("step_sha256", "part.step"),
                ("mesh_sha256", "part.msh"),
            ]:
                if not row.get(field):
                    continue
                stored = read(row["id"] + "/" + name)
                if sha256(stored).hexdigest() != row[field]:
                    raise ValueError(f"artifact hash mismatch in {name}")
                fresh = work / name
                if not fresh.is_file():
                    raise ValueError(f"{row['id']}: missing replay artifact")
                blob = fresh.read_bytes()
                if name == "part.step":
                    stored, blob = step_payload(stored), step_payload(blob)
                if stored != blob:
                    raise ValueError(f"{row['id']}: non-reproducible {name}")
            # Compare all worker measurements, including failures, traces,
            # sample locations, reverse classifications and overlap settings.
            ignored = {"seconds", "step_sha256"}
            if interrupted:
                if (
                    row["mesh_outcome"] != "interrupted"
                    or row["eligibility"] == "screened"
                    or replay.get("error")
                ):
                    raise ValueError("inconsistent interrupted observation")
                ignored.update(("error", "eligibility", "mesh_outcome", "experiment"))
            meta = {
                "id",
                "family",
                "kind",
                "target",
                "parent",
                "child",
                "contract",
                "batch",
            }
            expected = {k: v for k, v in row.items() if k not in meta | ignored}
            measured = {k: v for k, v in replay.items() if k not in ignored}
            if bool(replay.get("step_sha256")) != bool(row.get("step_sha256")) or key(
                expected
            ) != key(measured):
                raise ValueError(f"{row['id']}: measurements differ on replay")

    with ThreadPoolExecutor(4) as pool:
        for _ in pool.map(verify, zip(cases, rows, strict=True)):
            pass
