import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from forge.cases import variants
from forge.invariants import contract, verify
from forge.run import attempt, campaign, summarize
from forge.studio import freeze
from test_studio import studio


class EngineeringContract(unittest.TestCase):
    def test_control_and_fault_need_distinct_measured_geometry(self):
        doc = studio("guide")
        doc["edits"][0]["replace"] = ["box", 26, 0, "$offset", 15, "$width", 15]
        doc["edits"].append(
            {
                **doc["edits"][1],
                "id": "long_parallel",
                "replace": ["cylinder", 10, 12, -6, 0, 0, 28, 3],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            group = campaign([doc], Path(tmp) / "replay", workers=4)["families"][
                "guide"
            ]
        self.assertEqual(group["positive_pass"], 7)
        self.assertEqual(group["target_detected"], 4)
        self.assertTrue(group["no_distinct_control"])
        self.assertEqual(
            group["indistinguishable_faults"],
            [["guide-parallel", "guide-long_parallel"]],
        )
        self.assertFalse(group["qualified"])

    def test_blocked_guide_full_legacy_qualification(self):
        doc = studio("guide")
        doc["program"][1]["shape"] = doc["edits"].pop()["replace"]
        complete = next(variants(doc))
        doc["spec"].pop("topology")
        doc["spec"]["regions"][0]["shape"] = ["cylinder", 8, 12, -4, 7, 0, 14, 2.95]
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(3) as pool:
            root = Path(tmp)
            rows = list(pool.map(lambda c: attempt(c, root, 30), variants(doc)))
            legacy = summarize(rows)["families"]["guide"]
            self.assertTrue(legacy["qualified"])
            self.assertEqual(
                (legacy["positive_pass"], legacy["target_detected"]), (7, 2)
            )
            self.assertEqual(rows[0]["crosscheck"]["checked"], 144)
            self.assertEqual(rows[0]["crosscheck"]["disagreements"], 0)
            strict = attempt({**complete, "id": "full"}, root, 30)
            self.assertEqual(strict["checks"]["roundtrip"]["status"], "pass")
            self.assertEqual(strict["status"], "fail")
            self.assertAlmostEqual(
                strict["checks"]["region:channel"]["occupied_fraction"], 0.25, places=4
            )
            with self.assertRaisesRegex(ValueError, "mandatory"):
                campaign([doc], root / "blocked")
            doc["spec"]["topology"] = {"handles": 1, "cavities": 0}
            with self.assertRaisesRegex(ValueError, "mandatory"):
                freeze(
                    {k: doc[k] for k in ("brief", "family", "parameters")},
                    lambda req: {"spec": doc["spec"], "interfaces": ["channel"]},
                )

    def test_registered_public_contracts(self):
        for family in ("guide", "carrier", "shoe", "nozzle"):
            doc = studio(family)
            verify(doc, contract(doc), challenges=True)
            doc["brief"] += " extra"
            with self.assertRaisesRegex(ValueError, "match"):
                contract(doc)

    def test_effective_volume_not_names_or_tool_lengths(self):
        for shape, expect in [
            (["cylinder", 18, 14, 18, 0, 0, -25, 2], "void"),
            (["z", 18, 14, 0, 14, 2], "void"),
            (["z", 18, 14, 1, 5, 1], "material"),
        ]:
            doc = studio("carrier")
            doc["spec"]["regions"].append(
                {"id": "alias", "expect": expect, "shape": shape}
            )
            with (
                self.subTest(shape=shape),
                self.assertRaisesRegex(ValueError, "duplicate|contradictory"),
            ):
                verify(doc, contract(doc))

    def test_missing_parameter_scope_and_fake_targets(self):
        doc = studio("guide")
        doc["spec"]["parameter_regions"][0]["cad_only"] = True
        with self.assertRaisesRegex(ValueError, "mandatory"):
            verify(doc, contract(doc))
        doc = studio("guide")
        doc["edits"][2]["target"] = "topology"
        with self.assertRaisesRegex(ValueError, "challenge"):
            verify(doc, contract(doc), challenges=True)
