import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "apply_game_enrichment_issue.py"
SPEC = importlib.util.spec_from_file_location("apply_game_enrichment_issue_test", SCRIPT)
PARSER = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = PARSER
SPEC.loader.exec_module(PARSER)


class ManualIssueEditorTests(unittest.TestCase):
    def make_event(self, author="sausainias-dev"):
        body = """### Product ID (Xbox Store ID)
AAAA1111AAAA

### Žaidimo pavadinimas
Example Game

### Pagrindinė istorija (val.)
20

### Istorija + papildomas turinys (val.)
32

### 100 % / completionist (val.)
55

### Įvertinimo metodas
HowLongToBeat average

### Trukmės šaltinio URL
https://howlongtobeat.com/game/123

### Patikimumas
High

### Lietuviškas aprašymas
Lietuviškas aprašymas.

### Angliškas aprašymas
English description.

### DLC / plėtiniai (po vieną eilutėje)
Example Expansion | example-expansion | https://example.com/dlc | 2024 | yes | no

### Žaidimo režimai (kableliais)
Single-Player, Co-Op

### SEO puslapio pavadinimas
Example Game – Game Pass
"""
        return {
            "issue": {
                "number": 123,
                "title": "[Game data] Example Game",
                "body": body,
                "html_url": "https://github.com/sausainias-dev/xbox-essential-sync/issues/123",
                "user": {"login": author},
            }
        }

    def test_owner_issue_form_converts_to_shared_manual_enrichment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event_path = root / "event.json"
            output = root / "manual-game-enrichment.json"
            event_path.write_text(json.dumps(self.make_event()), encoding="utf-8")
            result = PARSER.apply_issue(event_path, output)
            self.assertEqual(result["product_id"], "AAAA1111AAAA")
            self.assertEqual(result["sections_updated"], ["playtime", "descriptions", "fields", "dlc"])
            data = json.loads(output.read_text(encoding="utf-8"))
            entry = data["games"]["AAAA1111AAAA"]
            self.assertEqual(entry["playtime"]["main_story_hours"], 20)
            self.assertEqual(entry["descriptions"]["lt"], "Lietuviškas aprašymas.")
            self.assertEqual(entry["dlc"][0]["slug"], "example-expansion")

    def test_form_edits_merge_and_blank_fields_do_not_delete_existing_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event_path = root / "event.json"
            output = root / "manual-game-enrichment.json"
            output.write_text(json.dumps({
                "schema_version": 1,
                "games": {
                    "AAAA1111AAAA": {
                        "playtime": {"main_story_hours": 18, "completionist_hours": 40},
                        "descriptions": {"lt": "Senesnis tekstas", "en": "Old English"},
                        "dlc": [{"name": "Old DLC", "slug": "old-dlc"}],
                    }
                }
            }), encoding="utf-8")
            event_path.write_text(json.dumps(self.make_event()), encoding="utf-8")
            PARSER.apply_issue(event_path, output)
            data = json.loads(output.read_text(encoding="utf-8"))
            entry = data["games"]["AAAA1111AAAA"]
            self.assertEqual(entry["playtime"]["main_story_hours"], 20)
            self.assertEqual(entry["playtime"]["completionist_hours"], 55)
            self.assertEqual(entry["descriptions"]["lt"], "Lietuviškas aprašymas.")
            self.assertEqual(entry["descriptions"]["en"], "English description.")
            self.assertEqual(len(entry["dlc"]), 2)

    def test_only_repository_owner_can_submit_editor_form(self):
        with tempfile.TemporaryDirectory() as temp:
            event_path = Path(temp) / "event.json"
            event_path.write_text(json.dumps(self.make_event("someone-else")), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "tik saugyklos savininkas"):
                PARSER.apply_issue(event_path, Path(temp) / "output.json")

    def test_invalid_source_url_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            event = self.make_event()
            event["issue"]["body"] = event["issue"]["body"].replace(
                "https://howlongtobeat.com/game/123", "javascript:alert(1)"
            )
            event_path = Path(temp) / "event.json"
            event_path.write_text(json.dumps(event), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "https"):
                PARSER.apply_issue(event_path, Path(temp) / "output.json")


if __name__ == "__main__":
    unittest.main()
