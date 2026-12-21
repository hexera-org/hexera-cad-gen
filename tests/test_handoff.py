import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import exchange, package
from data_gen.cases import variants
from data_gen.run import attempt


class HandoffTests(unittest.TestCase):
    def test_passage_controls(self):
        cases = {c["id"]: c for c in variants(exchange.document("manifold"))}
        for label in ("nominal", "breakthrough", "blind_outlet"):
            case = cases["manifold-" + label]
            with self.subTest(case=case["id"]), TemporaryDirectory() as tmp:
                attempt(case, Path(tmp), 30)
                step = (Path(tmp) / case["id"] / "part.step").read_bytes()
                if label == "nominal":
                    report = package.inspect_handoff("manifold", step)
                    self.assertAlmostEqual(
                        report["connected_void_mm3"], 2873.781, places=2
                    )
                    self.assertAlmostEqual(report["ports"]["z_max"]["diameter_mm"], 6)
                else:
                    with self.assertRaisesRegex(ValueError, "void_count"):
                        package.inspect_handoff("manifold", step)

    def test_gauges_allow_oversize_but_port_contract_does_not(self):
        steps = exchange.document("manifold")["program"]
        steps[2]["shape"][-1] = 4.01
        files = exchange.program_files("manifold", steps)
        with self.assertRaisesRegex(ValueError, "port_rim"):
            package.inspect_handoff("manifold", files["model.step"])

    def test_walls_and_replay(self):
        for name, count in [("channel_20_24_3", 3), ("tube_20_24_3", 4)]:
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                files = exchange.program_files(name, exchange.document(name)["program"])
                root = Path(tmp) / name
                package.publish(root, files)
                report = package.verify(root, handoff=True)
                step = files["model.step"]
                self.assertEqual(report["step_sha256"], sha256(step).hexdigest())
                walls = report["handoff"]["walls"]
                self.assertEqual(len(walls), count)
                self.assertAlmostEqual(walls["top"]["midplane_mm"], 22.5)
                self.assertAlmostEqual(walls["web"]["thickness_mm"], 3)
                with self.assertRaisesRegex(ValueError, "wall_face"):
                    package.inspect_handoff(name[:-1] + "2", step)
                with self.assertRaisesRegex(ValueError, "unsupported_profile"):
                    package.inspect_handoff("guide", step)
                (root / "model.step").write_bytes(step + b" ")
                with self.assertRaisesRegex(ValueError, "replay mismatch"):
                    package.verify(root, handoff=True)
