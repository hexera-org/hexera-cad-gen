import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import exchange, package, sections
from data_gen.cases import variants
from data_gen.strict import loads


class SectionTests(unittest.TestCase):
    def test_frozen_population(self):
        self.assertEqual(len(exchange.ALL_BRIEFS), 148)
        counts = Counter()
        for name in sections.CONFIGS:
            (case,) = variants(exchange.document(name))
            counts[case["family"]] += 1
        self.assertEqual(
            counts,
            {
                "heat_bar": 9,
                "tie_tube": 5,
                "torsion": 5,
                "flexure": 17,
                "i_beam": 27,
                "channel": 27,
                "tube": 27,
            },
        )
        self.assertEqual(
            sections.dimensions("flexure_web_100")["exceeds_stock"], ["web"]
        )
        self.assertEqual(sections.dimensions("tie_tube_wall_100")["exceeds_stock"], [])
        with self.assertRaises(ValueError):
            exchange.document("tube_20_24_9")

    def test_geometry_and_replay(self):
        for name in (
            "heat_bar_height_10",
            "tie_tube",
            "torsion",
            "flexure_web_25",
            "i_beam_16_20_4",
            "channel_24_28_2",
            "tube_20_24_3",
        ):
            with self.subTest(name=name):
                files = exchange.program_files(name, exchange.document(name)["program"])
                metadata = loads(files["metadata.json"])
                facts = metadata["measured_step"]
                self.assertEqual(
                    metadata["measured_section"], sections.verify(name, facts)
                )
                facts["inertia_mm5"][4] *= 1.001
                with self.assertRaisesRegex(ValueError, "section mismatch"):
                    sections.verify(name, facts)
        self.assertAlmostEqual(metadata["measured_section"]["area_mm2"], 228)
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "tube"
            package.publish(root, files)
            self.assertTrue(package.verify(root)["verified"])
            metadata["section"]["dimensions_mm"]["wall"] = 4
            (root / "metadata.json").write_bytes(package.encode(metadata))
            with self.assertRaisesRegex(ValueError, "replay mismatch"):
                package.verify(root)

    def test_open_and_closed_profiles_are_not_interchangeable(self):
        steps = exchange.document("channel_20_24_3")["program"]
        with self.assertRaisesRegex(ValueError, "CAD probe failed"):
            exchange.program_files("tube_20_24_3", steps)
