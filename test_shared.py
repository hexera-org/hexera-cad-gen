import unittest
from copy import deepcopy
from pathlib import Path

import gmsh

from designs import DESIGNS
from forge.shared import LEVELS, assess, measure, validate_pair
from forge.strict import key, loads

DATA = Path(__file__).parent / "data/v9"


class MatchedMechanics(unittest.TestCase):
    def test_rail_remeshing_can_reverse_the_answer(self):
        design = next(d for d in DESIGNS if d.family == "rail")
        previous = loads((DATA.parent / "refinement-v7.json").read_bytes())
        prior = next(
            r
            for r in previous["comparisons"]
            if r["family"] == "rail" and r["edit"] == "suppress"
        )
        self.assertGreater(prior["delta"][previous["levels_mm"].index(2.0)], 0)
        gmsh.initialize([], readConfigFiles=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            fresh = measure(design, 2.0)
        finally:
            gmsh.finalize()
        keep, full = (fresh["actions"][a] for a in ("keep", "suppress"))
        self.assertEqual((fresh["shared_cells"], fresh["added_cells"]), (4114, 54))
        self.assertGreater(validate_pair(fresh)["volume_error"], 0.09)
        for order in ("p1", "p2"):
            self.assertLess(
                full[order]["compliance_nmm"], keep[order]["compliance_nmm"]
            )
        saved = loads((DATA / "uniform/pairs.json").read_bytes())
        row = next(r for r in saved if (r["family"], r["size_mm"]) == ("rail", 2.0))
        for field in ("stock_sha256", "ends_sha256"):
            self.assertEqual(row[field], fresh[field])
        for action in ("keep", "suppress"):
            for order in ("p1", "p2"):
                self.assertAlmostEqual(
                    fresh["actions"][action][order]["compliance_nmm"],
                    row["actions"][action][order]["compliance_nmm"],
                    places=9,
                )

    def test_inconsistent_physics_even_if_energy_balances(self):
        rows = loads((DATA / "uniform/pairs.json").read_bytes())
        for action, order, factor, reason in [
            ("suppress", "p2", 1.5, "unloaded material"),
            ("keep", "p2", 0.1, "enrichment"),
        ]:
            altered = deepcopy(rows[0])
            p = altered["actions"][action][order]
            p["compliance_nmm"] *= factor
            p["energy_nmm"] *= factor
            with self.assertRaisesRegex(ValueError, reason):
                validate_pair(altered)
        with self.assertRaises(ValueError):
            assess(rows[:-1])
        rows[1]["focused"] = True
        with self.assertRaisesRegex(ValueError, "mixed"):
            assess(rows)

    def test_recompute_published_comparisons(self):
        for name in ("uniform", "local"):
            root = DATA / name
            rows, report, plan = (
                loads((root / (file + ".json")).read_bytes())
                for file in ("pairs", "report", "plan")
            )
            self.assertEqual(
                report,
                {
                    "levels_mm": list(LEVELS),
                    "comparisons": assess(rows),
                    "plan": key(plan),
                    "pairs": key(rows),
                },
            )
            self.assertEqual(len(rows), 18)
            self.assertTrue(all(r["focused"] is (name == "local") for r in rows))
            self.assertFalse(any("error" in r for r in rows))
            if name == "local":
                self.assertTrue(
                    all(c["all_feature_pass"] for c in report["comparisons"].values())
                )
                self.assertEqual(
                    {
                        k
                        for k, c in report["comparisons"].items()
                        if c["status"] == "stable_screen"
                    },
                    {"strap", "window", "pocket"},
                )
            if name == "uniform":
                self.assertTrue(
                    all(
                        item["all_global_pass"]
                        and not item["all_feature_pass"]
                        and item["status"] == "ambiguous"
                        for item in report["comparisons"].values()
                    )
                )
