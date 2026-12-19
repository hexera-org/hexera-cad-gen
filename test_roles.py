import tempfile
import unittest
from pathlib import Path

from forge.strict import loads
from forge.studio import ROLES, freeze, studio
from test_studio import studio as load_design


class Roles(unittest.TestCase):
    def setUp(self):
        self.doc = load_design("shoe")
        self.brief = {k: self.doc[k] for k in ("family", "brief", "parameters")}
        self.identities = {k: "test " + k for k in ROLES}

    def test_blind_contract_then_cad_then_challenges(self):
        seen = []

        def spec(r):
            self.assertEqual(set(r), {"brief", "parameters", "instructions"})
            seen.append("requirements")
            return {"spec": self.doc["spec"], "interfaces": ["insert"]}

        def author(r):
            seen.append("author")
            self.assertNotIn("program", r)
            self.assertNotIn("edits", r)
            self.assertEqual(r["required_step_ids"], ["insert"])
            r["spec"]["regions"] = []
            return self.doc["program"]

        def challenger(r):
            seen.append("challenger")
            self.assertEqual(r["spec"], self.doc["spec"])
            self.assertEqual(r["program"], self.doc["program"])
            r["spec"].clear()
            return self.doc["edits"]

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session"
            result = studio(
                self.brief,
                path,
                dict(zip(ROLES, (spec, author, challenger), strict=True)),
                self.identities,
                workers=3,
            )
            self.assertEqual(result["status"], "qualified")
            self.assertEqual(seen, list(ROLES))
            self.assertEqual(
                loads((path / "challenged.json").read_text())["spec"], self.doc["spec"]
            )

    def test_weak_requirements_before_design(self):
        with self.assertRaises(ValueError):
            freeze(self.doc, lambda _: None)
        for k in ("regions", "parameter_regions"):
            with self.assertRaises(ValueError):
                freeze(
                    self.brief,
                    lambda _, k=k: {
                        "spec": {**self.doc["spec"], k: []},
                        "interfaces": ["insert"],
                    },
                )
