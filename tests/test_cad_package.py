import json
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

from data_gen.cad import agent, package
from data_gen.cad.catalog import CATALOG, defaults, design
from data_gen.strict import loads
from ops import cli


class CadPackage(unittest.TestCase):
    def test_reference(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "collection"
            result = agent.collection(root)
            self.assertEqual(result["distinct_measurements"], 3)
            self.assertEqual(len((root / "attempts.jsonl").read_text().splitlines()), 3)
            for family in CATALOG:
                path = root / family
                self.assertEqual(
                    package.verify(path)["design_id"], result["parents"][family]
                )
                self.assertEqual(
                    len(ElementTree.parse(path / "views.svg").getroot()), 5
                )
                metadata = loads((path / "metadata.json").read_bytes())
                report = loads((path / "verification.json").read_bytes())
                self.assertEqual(len(report["regenerations"]), 6)
                self.assertEqual(
                    set(metadata["measured_regions"]),
                    {r["id"] for r in metadata["selectors"]},
                )
                for row in report["regenerations"]:
                    if "gap" in row["edit"]:
                        self.assertAlmostEqual(
                            row["volume_mm3"], metadata["measured_step"]["volume_mm3"]
                        )
                        self.assertAlmostEqual(
                            row["rules"]["gap_mm"]["measured"],
                            row["edit"]["gap"],
                            places=6,
                        )
                    if "fins" in row["edit"]:
                        self.assertEqual(
                            len(row["interfaces"]), 1 + 2 * row["edit"]["fins"]
                        )
            with self.assertRaises(FileExistsError):
                agent.collection(root)

    def test_rehashed_tamper(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "part"
            files = package.build("bushing", {"bore": 12, "length": 40, "flange": 5})
            package.publish(root, files)
            self.assertEqual(len(loads(files["verification.json"])["regenerations"]), 4)
            for name in ("model.step", "metadata.json", "verification.json"):
                forged = (
                    files[name].replace(b"bronze", b"steel")
                    if name == "metadata.json"
                    else files[name] + b" "
                )
                (root / name).write_bytes(forged)
                manifest = loads(files["manifest.json"])
                manifest["sha256"][name] = sha256(forged).hexdigest()
                (root / "manifest.json").write_bytes(package.encode(manifest))
                with self.assertRaisesRegex(ValueError, "replay mismatch"):
                    package.verify(root)
                (root / name).write_bytes(files[name])
            (root / "manifest.json").write_bytes(files["manifest.json"])
            (root / "extra").symlink_to(root / "design.json")
            with self.assertRaises(ValueError):
                package.verify(root)

    def test_constraints(self):
        for invalid in (True, 11, 20.5, "16", None, [], {}):
            with self.assertRaises(ValueError):
                design("bushing", defaults("bushing") | {"bore": invalid})
        with self.assertRaises(ValueError):
            design("sink", defaults("sink") | {"extra": 1})

    def test_correction(self):
        log = []

        def propose(message):
            self.assertIs(message["store"], False)
            self.assertTrue(message["text"]["format"]["strict"])
            if not log:
                return package.encode({"parameters": defaults("sink") | {"height": 80}})
            self.assertEqual(loads(message["input"])["feedback"], ["range_height"])
            return agent.reference(message)

        agent.attempt("sink", propose, log.append)
        self.assertEqual([r["status"] for r in log], ["rejected", "accepted"])

    def test_bounded_private_rejection(self):
        log = []
        replies = iter(
            [
                b'{"parameters":{},"parameters":{}}',
                b'{"path":"/private/canary"}',
                b"x" * 2049,
            ]
        )
        with self.assertRaisesRegex(ValueError, "attempt limit"):
            agent.attempt("sink", lambda _: next(replies), log.append)
        self.assertEqual(len(log), 3)
        self.assertNotIn("canary", json.dumps(log))

    @patch("builtins.print")
    def test_commands(self, output):
        with (
            TemporaryDirectory() as temp,
            patch.dict("os.environ", {"DATA_GEN_CALLER": temp}),
        ):
            self.assertEqual(cli.main(["cad-list"]), 0)
            self.assertEqual(
                cli.main(["cad-build", "clevis", "demo", "--parameters", '{"pin":9}']),
                0,
            )
            self.assertEqual(cli.main(["cad-verify", "demo"]), 0)
            self.assertEqual(
                cli.main(
                    ["cad-build", "sink", "bad", "--parameters", '{"fins":6,"fins":8}']
                ),
                1,
            )
            self.assertFalse((Path(temp) / "bad").exists())
