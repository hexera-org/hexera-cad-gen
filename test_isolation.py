import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forge.author import adapter
from forge.isolation import ENV, kernel


class Isolation(unittest.TestCase):
    def test_adapter_cannot_reach_other_roles_host_or_network(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, FORGE_SECRET="secret"),
        ):
            hidden = Path(tmp) / "other-role.json"
            hidden.write_text("not public")
            code = """import json, os, resource, socket, sys
print(json.dumps([os.getenv('FORGE_SECRET'),os.path.exists(json.load(sys.stdin)),
    os.path.exists('/proc/1/root/etc/passwd'), socket.if_nameindex(),
    resource.getrlimit(resource.RLIMIT_FSIZE)]))"""
            result = adapter([sys.executable, "-c", code], str(hidden), 10)
            self.assertEqual(result, [None, False, False, [[1, "lo"]], [65537, 65537]])

    def test_kernel_has_only_runtime_source_and_case(self):
        import subprocess

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, FORGE_SECRET="secret"),
        ):
            command = kernel(Path(tmp), "worker", "/work")
            probe = command[: command.index("-m")] + [
                "-c",
                """import os, socket
assert 'FORGE_SECRET' not in os.environ
assert os.path.exists('/src/forge/worker.py') and not os.path.exists('/src/data')
assert socket.if_nameindex() == [(1, 'lo')]
""",
            ]
            subprocess.run(probe, env=ENV, check=True, timeout=10)
