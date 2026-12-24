"""Read isolated STEP wall and solid-region measurements, bound to the input bytes."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..isolation import ENV, kernel
from ..strict import key, loads
from . import attachment, critic


def inspect(raw, gauges, *, support=None):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= attachment.LIMIT:
        raise ValueError("invalid interface solid")
    request = {"sha256": attachment.digest(raw), "gauges": gauges}
    if support is not None:
        request["support"] = support
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "member.step").write_bytes(raw)
        subprocess.run(
            kernel(root, "cad.interface_worker", attachment.encode(request).decode()),
            env=ENV,
            check=True,
            timeout=40,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        report = loads(critic._artifact(root, "interfaces.json"))
    if report["request_id"] != key(request) or len(report["regions"]) != len(gauges):
        raise ValueError("unbound interfaces")
    return report
