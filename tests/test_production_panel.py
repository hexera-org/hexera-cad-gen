import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ops import production
from ops import production_panel as panel


class PanelTests(unittest.TestCase):
    def test_section_witnesses_do_not_read_model_answers(self):
        rgb = np.full((280, 280, 3), 248, np.uint8)
        pin = panel.COLORS["pin"]
        self.assertFalse(panel.pixel_witness("shaft", rgb)["positive"])
        rgb[140, 100:180] = pin
        self.assertTrue(panel.pixel_witness("shaft", rgb)["positive"])
        rgb[137:143, 80:200] = panel.COLORS["keeper"]
        self.assertFalse(panel.pixel_witness("keeper", rgb)["positive"])
        rgb[70:140, 80:86] = panel.COLORS["keeper"]
        self.assertTrue(panel.pixel_witness("keeper", rgb)["positive"])
        rgb[:100] = panel.COLORS["hub"]
        rgb[110:] = panel.COLORS["plate"]
        self.assertTrue(panel.pixel_witness("lug", rgb)["positive"])
        rgb[100:] = panel.COLORS["plate"]
        self.assertFalse(panel.pixel_witness("lug", rgb)["positive"])

    def test_rejects_swapped_bom_and_placement(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for k in ("assembly", "pin"):
                (folder / (k + ".step")).write_bytes(k.encode())
            a = panel.digest(folder, "assembly.step")
            p = panel.digest(folder, "pin.step")
            production.save(
                folder / "assembly.step.json",
                {
                    "assembly_sha256": a,
                    "solid_count": 1,
                    "release": "HOLD",
                    "instances": {
                        "pin": {"file": "pin.step", "translation_mm": [0, 0, 0]}
                    },
                    "parts": {"pin.step": {"quantity": 1, "sha256": p}},
                },
            )
            production.save(
                folder / "pin.step.json",
                {
                    "assembly_sha256": a,
                    "file": "pin.step",
                    "instances": ["pin"],
                    "quantity": 1,
                    "sha256": p,
                },
            )
            placement = folder / "Placement-mm.csv"
            placement.write_text(
                "instance,file,dx_mm,dy_mm,dz_mm\npin,pin.step,0,0,0\n"
            )
            bom = folder / "BOM.csv"
            bom.write_text("item,quantity,release\npin,1,HOLD\n")
            self.assertTrue(panel.inventory(folder, a)["bom_matches"])
            bom.write_text("item,quantity,release\nhub,1,HOLD\n")
            with self.assertRaisesRegex(ValueError, "BOM"):
                panel.inventory(folder, a)
            placement.write_text(
                "instance,file,dx_mm,dy_mm,dz_mm\npin,pin.step,1,0,0\n"
            )
            with self.assertRaisesRegex(ValueError, "placement"):
                panel.inventory(folder, a)

    def test_reviewed_without_controls_rejected(self):
        with self.assertRaisesRegex(ValueError, "missing inspections"):
            panel.trace(
                None, {"family_order": ["00", "03"], "specialists": {}, "trials": {}}
            )
