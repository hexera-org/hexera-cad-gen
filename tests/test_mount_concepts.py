import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from ops import mount_concepts as pilot
from ops import rail_checks as rails
from ops import rail_geometry


def layout(kind):
    drawing = {
        "rails": [144, 29, 53, 6],
        "slide": [116.4, 87.2, 6],
        "clamp": [41, 36.8, 10.5, 3.4],
    }
    if kind == "strip":
        drawing["strip"] = [137, 9, 6, 39]
    else:
        drawing["roller"] = [16, 48.1]
    return drawing


class ConceptTests(unittest.TestCase):
    def test_open_selection_is_not_an_architecture_menu(self):
        body = pilot.body()
        for name in ("roller", "deck", "carriage", "strip"):
            self.assertNotIn(name, (body["instructions"] + body["input"]).lower())
        self.assertFalse(body["tools"] or body["store"])

    def test_private_or_unreviewed_content_never_forwarded(self):
        with self.assertRaises(ledger.Halt):
            pilot.validate({"concepts": [{"path": "/tmp/secret"}]})
        with self.assertRaises(ValueError):
            pilot.layout_body({"concepts": [{}]}, 0)
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            for function, cents in ((pilot.generate, 16), (pilot.dimensions, 47)):
                for flag, cap in ((1, cents), (False, cents), (True, cents + 1)):
                    with self.assertRaises(ValueError):
                        function(Path(tmp) / "case", consent=flag, cents=cap)
            send.assert_not_called()

    def test_direct_slots_have_a_geometric_contradiction(self):
        conflict = rails.deck_conflict()
        self.assertEqual(conflict["overlap_length_mm"], 13)
        self.assertEqual(conflict["maximum_web_mm"], 2.2)
        self.assertLess(conflict["maximum_web_mm"], conflict["required_web_mm"])

    def test_swept_limit_not_legacy_slide_blank(self):
        for kind in ("strip", "roller"):
            row = layout(kind)
            self.assertEqual(rails.inspect(row, kind), [])
            row["slide"][0] = 125
            self.assertIn("rail_envelope", rails.inspect(row, kind))

    def test_bad_shapes_do_not_reach_cad(self):
        for bad in (None, {}, [1], {"infeasible": True}):
            self.assertEqual(rails.inspect(bad, "strip"), ["invalid_drawing"])
        for value in (True, 0, 0.01, -6, "6", float("nan")):
            row = layout("roller")
            row["slide"][2] = value
            self.assertEqual(rails.inspect(row, "roller"), ["invalid_drawing"])

    def test_failed_draft_not_ranked_even_if_smallest(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(rail_geometry, "fixed_parts") as build,
        ):
            row = layout("roller")
            row["slide"][1] = 87
            row["clamp"][3] = 3.5
            result = rail_geometry.evaluate(Path(tmp) / "bad", row, "roller")
            self.assertIn("registration", result["issues"])
            build.assert_not_called()
        self.assertEqual(
            pilot.ranking(
                {
                    "bad": result,
                    "a": {"status": "clear", "custom_pieces": 5, "billet_mm3": 100},
                    "b": {"status": "clear", "custom_pieces": 3, "billet_mm3": 100},
                }
            ),
            ["b", "a"],
        )

    def test_rail_bore_and_guide_envelopes(self):
        row = layout("strip")
        row["strip"][-1] = 64
        self.assertIn("rail_web", rails.inspect(row, "strip"))
        row = layout("roller")
        row["roller"][1] = 47.5
        self.assertIn("guide_gap", rails.inspect(row, "roller"))
        row["roller"][0] = 50
        self.assertIn("roller_support", rails.inspect(row, "roller"))

    def test_material_includes_both_rails_and_custom_guides_only(self):
        for kind in ("strip", "roller"):
            stock = rails.stock_cost(layout(kind))
            total = 2 * 144 * 24 * 6 + 116.4 * 87.2 * 6
            if kind == "strip":
                total += 2 * 137 * 9 * 6
            self.assertAlmostEqual(stock["billet_mm3"], total)
            self.assertEqual(stock["custom_pieces"], 5 if kind == "strip" else 3)

    def test_guides_build_with_separate_rail_solids(self):
        with TemporaryDirectory() as tmp:
            bodies, guides, volume, targets = rail_geometry.fixed_parts(
                Path(tmp), layout("roller")
            )
            self.assertEqual((len(bodies), len(guides), targets), (2, 4, 12))
            self.assertGreater(volume, 0)
            self.assertEqual(len(set(bodies.values())), 2)

    def test_separate_wide_slot_followup_never_passes_original_limits(self):
        row = layout("roller")
        row["slide"][0] = 80
        row["clamp"] = [20, 37, 10.5, 3.5]
        row["slide"][1] = 87.6
        row["roller"][1] = 48.2
        result = rails.refine_roller(row)
        self.assertEqual(row["clamp"][3], 3.5)
        self.assertEqual(result["clamp"][3], 3.6)
        self.assertEqual(rails.inspect(result, "roller", wide=True), [])
        self.assertIn("guide_travel", rails.inspect(result, "roller"))
        result["clamp"][3] = 3.5
        self.assertIn("registration", rails.inspect(result, "roller", wide=True))

    def test_unapproved_previous_response_cannot_trigger_a_new_call(self):
        with (
            patch.object(pilot, "selection", return_value={"concepts": []}),
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            with self.assertRaisesRegex(ValueError, "unsupported concept"):
                pilot.dimensions(Path("/tmp/unused-concepts"), consent=True, cents=47)
            send.assert_not_called()

    def test_replay_rejects_an_edited_score_without_sending(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot, "layouts", return_value=[None, None]),
            patch.object(pilot, "revisions", return_value=[None, None]),
            patch.object(pilot, "selection", return_value={"preferred": 1}),
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            root = Path(tmp)
            result = pilot.score(root)
            self.assertFalse(result["ranking"])
            self.assertEqual(pilot.score(root, replay=True), result)
            (root / "verification/score.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "changed competition"):
                pilot.score(root, replay=True)
            send.assert_not_called()
