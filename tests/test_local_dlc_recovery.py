import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "import_theme_enrichment.py"
SPEC = importlib.util.spec_from_file_location("import_theme_enrichment_test", SCRIPT)
IMPORTER = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = IMPORTER
SPEC.loader.exec_module(IMPORTER)


class LocalDlcRecoveryTests(unittest.TestCase):
    def write_json(self, path, payload):
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_explicit_dlc_pc_aliases_merge_and_keep_playtime_and_full_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            index_path = root / "xbox-catalogue-dlc-index.json"
            metadata_path = root / "xbox-catalogue-local-metadata.json"
            playtime_path = root / "xbox-catalogue-playtime.json"
            self.write_json(index_path, {
                "schema_version": 1,
                "records": [{
                    "canonical_content_id": "dlc:doom-eternal-the-ancient-gods-part-one-2020",
                    "name": "DOOM Eternal: The Ancient Gods - Part One",
                    "year": 2020,
                    "entity_type": "dlc",
                    "is_game": False,
                    "is_dlc": True,
                    "aliases": ["DOOM Eternal: The Ancient Gods - Part One"],
                    "playtime": {"main_story_hours": 5.0},
                    "sources": [],
                }]
            })
            self.write_json(metadata_path, {"updated_at": "2026-12-25", "games": [
                {
                    "name": "DOOM Eternal: The Ancient Gods - Part One",
                    "year": 2020,
                    "is_dlc": True,
                    "description": "Locally researched DLC description",
                    "plan_added_dates": {"ultimate": "2021-01-01"},
                },
                {
                    "name": "DOOM Eternal: The Ancient Gods - Part One (PC)",
                    "year": 2020,
                    "is_dlc": True,
                    "description": "PC edition note",
                },
                {
                    "name": "Regular Game",
                    "year": 2024,
                    "is_dlc": False,
                },
            ]})
            self.write_json(playtime_path, {"games": [
                {
                    "name": "DOOM Eternal: The Ancient Gods - Part One",
                    "year": 2020,
                    "is_dlc": True,
                    "main_story_hours": 5.0,
                    "main_story_hours_type": "main_story",
                    "main_plus_extras_hours": 6.5,
                    "main_plus_extras_hours_type": "community_average",
                    "completionist_hours": 7.5,
                    "completionist_hours_type": "community_average",
                },
                {
                    "name": "DOOM Eternal: The Ancient Gods - Part One (PC)",
                    "year": 2020,
                    "is_dlc": True,
                    "main_story_hours": 5.0,
                    "main_plus_extras_hours": 6.5,
                    "completionist_hours": 7.5,
                },
            ]})

            result = IMPORTER.merge_recovered_dlc_assets(root)
            final = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(len(final["records"]), 1)
            dlc = final["records"][0]
            self.assertEqual(dlc["canonical_content_id"], "dlc:doom-eternal-the-ancient-gods-part-one-2020")
            self.assertIn("DOOM Eternal: The Ancient Gods - Part One (PC)", dlc["aliases"])
            self.assertTrue(dlc["is_dlc"])
            self.assertFalse(dlc["is_game"])
            self.assertEqual(dlc["playtime"]["main_story_hours"], 5.0)
            self.assertEqual(dlc["playtime"]["main_plus_extras_hours"], 6.5)
            self.assertEqual(dlc["playtime"]["completionist_hours"], 7.5)
            self.assertEqual(dlc["local_data"]["description"], "Locally researched DLC description")
            self.assertEqual(dlc["base_game_id"], None)
            self.assertEqual(result["explicit_dlc_rows_imported"], 2)

    def test_sell_auth_interface_locales_are_imported_once_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            theme = root / "theme"
            locales = theme / "locales"
            editorial = root / "editorial"
            locales.mkdir(parents=True)
            editorial.mkdir()
            for locale, content in (
                ("lt", {"hello": "Labas"}),
                ("en", {"hello": "Hello"}),
                ("de", {"hello": "Hallo"}),
            ):
                self.write_json(locales / f"{locale}.json", content)

            first = IMPORTER.import_theme_locales(theme, editorial)
            self.assertEqual(len(first["imported"]), 3)
            self.assertEqual(json.loads((editorial / "locales" / "lt.json").read_text())["hello"], "Labas")

            (editorial / "locales" / "lt.json").write_text(
                json.dumps({"hello": "Manually edited"}),
                encoding="utf-8",
            )
            second = IMPORTER.import_theme_locales(theme, editorial)
            self.assertEqual(second["imported"], [])
            self.assertEqual(json.loads((editorial / "locales" / "lt.json").read_text())["hello"], "Manually edited")

    def test_only_explicit_is_dlc_true_rows_are_classified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.write_json(root / "xbox-catalogue-dlc-index.json", {"records": []})
            self.write_json(root / "xbox-catalogue-local-metadata.json", {"games": [
                {"name": "Definitely a game", "is_dlc": False},
                {"name": "Unknown classification"},
            ]})
            self.write_json(root / "xbox-catalogue-playtime.json", {"games": []})
            IMPORTER.merge_recovered_dlc_assets(root)
            final = json.loads((root / "xbox-catalogue-dlc-index.json").read_text(encoding="utf-8"))
            self.assertEqual(final["records"], [])


if __name__ == "__main__":
    unittest.main()
