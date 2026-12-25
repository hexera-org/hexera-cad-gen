import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, thread
from data_gen.strict import key
from ops import thread_study as study


def fixture():
    stations = []
    members = {}
    placements = {}
    for i in range(4):
        x, y = 38 * math.cos(i * math.pi / 2), 38 * math.sin(i * math.pi / 2)
        stations.append({"xy_mm": [x, y], "length_mm": 24, "projection_mm": 1.8})
        for name, a, b in [
            ("bolt", 0, 28),
            ("nut", 1.8, 6.8),
            ("lower", 6.8, 8.4),
            ("upper", 22.4, 24),
        ]:
            members[f"{name}_{i}"] = {"bounds": [x - 6, y - 6, a, x + 6, y + 6, b]}
        placements[f"bolt_{i}"] = ["bolt", [x, y, 24]]
        placements[f"nut_{i}"] = ["nut", [x, y, 1.8]]
    return {
        "members": members,
        "placements": placements,
        "stations": stations,
        "hardware_recipe": {
            "dimensions": {
                "length": 24,
                "head": 4,
                "flats": 10,
                "nut": 5,
                "shank": 3,
                "inner": 3.6,
                "holes": 4,
            }
        },
    }


class ThreadStudyTests(unittest.TestCase):
    def test_wrong_seat_and_moved_nut(self):
        joint = fixture()
        pair = thread.Pair()
        self.assertEqual(len(study.origins(joint, pair)), 4)
        joint["members"]["upper_3"]["bounds"][5] += 0.1
        with self.assertRaisesRegex(ValueError, "seat planes"):
            study.origins(joint, pair)
        joint = fixture()
        joint["placements"]["nut_1"][1][1] += 0.1
        with self.assertRaisesRegex(ValueError, "misplaced"):
            study.origins(joint, pair)
        joint = fixture()
        joint["hardware_recipe"]["dimensions"]["inner"] = 3
        with self.assertRaisesRegex(ValueError, "outside"):
            study.origins(joint, pair)

    def test_distinct_body_identification(self):
        joint = {
            "members": {"a": {"volume_mm3": 2, "center_mm": [0, 0, 3]}},
            "assembly": {"signatures": [[2, 0, 0, 3], [2, 0, 0, 4]]},
        }
        self.assertEqual(study.signatures(joint)["a"], [2, 0, 0, 3])
        del joint["members"]["a"]["center_mm"]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            study.signatures(joint)

    def test_source_pinning(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "input"
            root.mkdir(mode=0o700)
            output = Path(tmp) / "out"
            data = {"schema": study.bolted_cartridge.SCHEMA, "cases": {}, "skipped": []}
            (root / "summary.json").write_bytes(attachment.encode(data))
            for expected, issue in [
                ("wrong", "unexpected bolt"),
                (key(data), "incomplete hardware"),
            ]:
                with self.assertRaisesRegex(ValueError, issue):
                    study.run(root, output, expected=expected)
            self.assertFalse(output.exists())
