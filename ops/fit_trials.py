"""Static fit diagnostics with a plain shaft and a modeled helical ridge."""

import argparse
import json
import subprocess
from pathlib import Path

from data_gen.cad import fit, viewport
from data_gen.isolation import ENV, kernel
from data_gen.run import write


def run(root):
    root.mkdir(mode=0o700)
    files = {}
    for name in ("pin", "oversize", "sleeve", "shaft", "reversed", "smooth", "nut"):
        folder = root / name
        folder.mkdir()
        subprocess.run(
            kernel(folder, "cad.thread_fixture", name),
            env=ENV,
            timeout=40,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        files[name] = folder / "part.step"
        options = {"direction": [1, -1, 0.6], "detail": True, "cad_normals": True}
        if name == "nut":
            options["cutaway"] = True
        report, image = viewport.inspect(files[name], options)
        if report["solids"] != 1 or not report["views"]["custom"]["visible_pixels"]:
            raise ValueError("unusable fixture")
        (folder / "view.png").write_bytes(image)
        write(folder / "view.json", report)
    results = []
    for a, b, gap, want in [
        ("pin", "sleeve", 0.4, "clear"),
        ("pin", "sleeve", 0.6, "insufficient_clearance"),
        ("oversize", "sleeve", 0, "interference"),
        ("shaft", "nut", 0.01, "clear"),
        ("reversed", "nut", 0, "interference"),
        ("smooth", "nut", 0.01, "clear"),
    ]:
        result = fit.check(files[a], files[b], gap)
        results.append({"parts": [a, b], "expected": want, **result})
        write(root / "results.json", results)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    results = run(parser.parse_args().directory)
    print(
        json.dumps(
            [
                (r["parts"], r["status"], r["distance_mm"], r["overlap_mm3"])
                for r in results
            ]
        )
    )
    raise SystemExit(int(any(r["status"] != r["expected"] for r in results)))
