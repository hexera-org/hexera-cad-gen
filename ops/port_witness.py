"""Image-only wall search; independently test proposed points against reimported material."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, thread
from data_gen.cad import port_worker as worker
from data_gen.strict import key

from .production_metadata import HOLD, write
from .strength_study import read
from .vehicle_checks import require


def spans(mask):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    return edges.reshape(-1, 2).tolist()


def locate(panel, planes=(0, 1, 2)):
    """Only the image and strip layout enter here, not pitch, gauge or mutation."""
    require(
        panel.shape == (280, 280, 3) and planes in ((1,), (0, 1, 2)),
        "invalid port layout",
    )
    material = panel[:, :, 0] < 145
    candidates = []
    centers = None
    unknown = {"decision": "unclear", "hits": []}
    for i in planes:
        start = (worker.MARGIN + i * worker.STRIP) // 2
        stop = start + worker.STRIP // 2
        strip = material[start:stop]
        bands = spans(strip.any(axis=1))
        if len(bands) != 1:
            return unknown
        top, bottom = bands[0]
        if bottom - top < 10 or top == 0 or bottom == len(strip):
            return unknown
        body = strip[top + 1 : bottom - 1]
        walls = spans(body.all(axis=0))
        if len(walls) != 4 or min(b - a for a, b in walls) < 4:
            return unknown
        gaps = [(walls[j][1], walls[j + 1][0]) for j in range(3)]
        axes = np.array([(a + b) / 2 for a, b in gaps])
        if centers is not None and np.max(abs(axes - centers)) > 2:
            return unknown
        centers = axes
        for name, (a, b) in zip(worker.POSITIONS[1:], gaps, strict=True):
            if b - a < 8:
                return unknown
            region = body[:, a + 2 : b - 2]
            if not region.any():
                continue
            bars = spans(region.all(axis=1))
            if len(bars) != 1 or bars[0][1] - bars[0][0] < 2:
                return unknown
            candidates.append(
                {
                    "port": name,
                    "pixel": [
                        int((a + b) // 2),
                        int(start + top + 1 + sum(bars[0]) // 2),
                    ],
                    "plane": i,
                }
            )
    locations = {hit["port"] for hit in candidates}
    if len(locations) > 1:
        return unknown
    return {"decision": next(iter(locations), "clear"), "hits": candidates}


def confirm(samples):
    if not samples:
        return []
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        request = {"suite": "port-witness/1", "samples": []}
        for i, (path, digest, point) in enumerate(samples):
            step = critic._artifact(path.parent, path.name)
            require(attachment.digest(step) == digest, "changed witness STEP")
            (work / f"probe-{i:02}.step").write_bytes(step)
            request["samples"].append({"sha256": digest, "point_mm": point})
        rows = thread._worker(work, "cad.port_worker", request, "ports.json")["results"]
    require(len(rows) == len(samples), "missing point confirmation")
    return rows


def validated(result):
    return result["inside"] is True and math.isclose(
        result["cube_overlap_mm3"], 0.02**3, rel_tol=1e-6, abs_tol=1e-12
    )


def survey(folder, rows, images):
    # Close both searches before projecting coordinates into the fixture frame.
    observations = {
        k: {"central": locate(rgb, (1,))["decision"], "sweep": locate(rgb)}
        for k, rgb in images.items()
    }
    samples = []
    hits = []
    for i, row in enumerate(rows):
        pitch, r, h = worker.PROFILES[row["profile"]]
        for hit in observations[row["sha256"]]["sweep"]["hits"]:
            u, v = hit["pixel"]
            j = hit["plane"]
            scale = worker.FIELD / 280
            x = (u - 139.5) * scale
            y = worker.PLANES[j]
            z = (
                h / 2
                + ((worker.MARGIN + (j + 0.5) * worker.STRIP) / 2 - v - 0.5) * scale
            )
            axis = (worker.POSITIONS.index(hit["port"]) - 2) * pitch
            hit.update(
                point_mm=[x, y, z],
                inside_gauge=math.hypot(x - axis, y) + 0.015 < r - 0.1 and 0 < z < h,
            )
            samples.append(
                (folder / f"part-{i:02}.step", row["sha256"], hit["point_mm"])
            )
            hits.append(hit)
    for hit, result in zip(hits, confirm(samples), strict=True):
        hit.update(
            confirmation=result, confirmed=hit["inside_gauge"] and validated(result)
        )
    return observations


def false_clears(package, benchmark, *, verify=False):
    """Reinspect existing single-bore false clears without changing the benchmark."""
    model = benchmark["models"].get("ministral")
    samples = []
    misses = []
    if model:
        points = {
            v["step_sha256"]: v["point_xz_mm"]
            for v in benchmark["location_witnesses"]["samples"]
        }
        fixtures = {v["sha256"]: v for v in benchmark["rows"]}
        for digest, decision in zip(
            model["test_order"], model["decisions"], strict=True
        ):
            row = fixtures[digest]
            if decision != 0 or not row["defect"]:
                continue
            stem = row["family"] + "-" + row["mutation"]
            entry = {
                "step_sha256": digest,
                "stem": stem,
                "volume_mm3": row["gauge"]["overlap_mm3"],
                "confirmed": False,
            }
            misses.append(entry)
            if points[digest] is None:
                continue
            x, z = points[digest]
            point = [x, 0.0, z]
            entry.update(
                point_mm=point,
                inside_gauge=abs(x) + 0.015 < row["required_radius_mm"] - 0.1
                and -0.99 < z < 10.99,
            )
            samples.append((package / "Benchmark" / (stem + ".step"), digest, point))
        require(
            len(misses) == model["score"]["false_clears"],
            "incomplete false clear audit",
        )
    located = [miss for miss in misses if "point_mm" in miss]
    for miss, proof in zip(located, confirm(samples), strict=True):
        miss.update(
            confirmation=proof, confirmed=miss["inside_gauge"] and validated(proof)
        )
    report = {
        "schema": "hexera/bore-misses/1",
        "benchmark_id": key(benchmark),
        "model_available": model is not None,
        "misses": misses,
        "confirmed": sum(v["confirmed"] for v in misses),
        **HOLD,
    }
    if verify:
        require(
            report == read(package / "Benchmark", "misses.json"),
            "changed obstruction evidence",
        )
    else:
        write(package / "Benchmark/misses.json", report)
    return report
