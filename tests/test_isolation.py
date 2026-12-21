import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data_gen.author import adapter
from data_gen.isolation import ENV, kernel
from data_gen.ledger import Halt


class Isolation(unittest.TestCase):
    def test_adapter_cannot_reach_other_roles_host_or_network(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, DATA_GEN_SECRET="secret"),
        ):
            hidden = Path(tmp) / "other-role.json"
            hidden.write_text("not public")
            code = """import json, os, resource, socket, sys
print(json.dumps([os.getenv('DATA_GEN_SECRET'),os.path.exists(json.load(sys.stdin)),
    os.path.exists('/proc/1/root/etc/passwd'), socket.if_nameindex(),
    resource.getrlimit(resource.RLIMIT_FSIZE)]))"""
            with self.assertRaisesRegex(Halt, "private content"):
                adapter([sys.executable, "-c", code], str(hidden), 10)
            # The trusted test probe must still try the real host path, but it
            # cannot obtain that path from a model request anymore.
            probe = code.replace("json.load(sys.stdin)", repr(str(hidden)))
            result = adapter([sys.executable, "-c", probe], {}, 10)
            self.assertEqual(result, [None, False, False, [[1, "lo"]], [65537, 65537]])

    def test_kernel_has_only_runtime_source_and_case(self):
        import subprocess

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, DATA_GEN_SECRET="secret"),
        ):
            command = kernel(Path(tmp), "worker", "/work")
            probe = command[: command.index("-m")] + [
                "-c",
                """import os, socket
assert 'DATA_GEN_SECRET' not in os.environ
assert os.path.exists('/src/data_gen/worker.py') and not os.path.exists('/src/data')
assert socket.if_nameindex() == [(1, 'lo')]
""",
            ]
            subprocess.run(probe, env=ENV, check=True, timeout=10)

    def test_adapter_work_and_tmp_are_memory_filesystems(self):
        code = """import json, os
mounts = {}
for line in open('/proc/mounts'):
    fields = line.split()
    if fields[1] in ('/work', '/tmp'):
        mounts[fields[1]] = fields[2]
for path in ('/work/canary', '/tmp/canary'):
    open(path, 'w').write('synthetic private content')
print(json.dumps([os.getcwd(), mounts]))
"""
        result = adapter([sys.executable, "-c", code], {}, 10)
        self.assertEqual(result, ["/work", {"/work": "tmpfs", "/tmp": "tmpfs"}])
