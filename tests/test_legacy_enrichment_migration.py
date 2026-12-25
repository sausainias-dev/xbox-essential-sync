import json
import tempfile
import unittest
from pathlib import Path

from scripts.migrate_legacy_enrichment import migrate


class LegacyEnrichmentMigrationTests(unittest.TestCase):
    def make_fixture(self, root: Path):
        editorial = root / "data" / "editorial"
        editorial.mkdir(parents=True)
        (root / "data").mkdir(exist_ok=True)
        (root / "data" / "catalogue.local.json").write_text(json.dumps({
            "schema_version": 1,
            "games": {
                "AAAA1111AAAA": {
                    "product_id": "AAAA1111AAAA",
                    "entity_type": "game",
                    "availability": {"is_current": True},
                    "data": {"name": "Example Game", "year": 2025},
                }
            },
            "dlc": {},
            "non_game_products": {},
            "manual_records": {},
        }), encoding="utf-8")
        (editorial / "manual-game-enrichment.json").write_text(json.dumps({
            "schema_version": 1,
            "games": {
                "AAAA1111AAAA": {
                    "name": "Example Game",
                    "playtime": {
                        "main_story_hours": 20,
                        "main_plus_extras_hours": 32,
                        "completionist_hours": 55,
                        "estimate_type": "HowLongToBeat average",
                        "source_url": "https://example.com/time",
                        "confidence": "high",
                    },
                    "fields": {
                        "game_modes": ["Single-Player"],
                        "game_style": ["Action RPG"],
                        "description": "Do not migrate into Microsoft-owned description",
                        "developer": "Do not migrate into Microsoft-owned developer",
                    },
                    "descriptions": {
                        "lt": "Lietuviškas aprašymas",
                        "en": "English description",
                    },
                    "dlc": [{
                        "name": "Example Expansion",
                        "requires_base_game": True,
                        "standalone_expansion": False,
                    }],
                }
            },
        }), encoding="utf-8")
        (editorial / "xbox-catalogue-local-metadata.json").write_text(json.dumps({
            "games": [{
                "name": "Example Game",
                "year": 2025,
                "main_story_hours": 12,
                "developer": "Legacy provider developer",
            }, {
                "name": "Example Expansion",
                "year": 2024,
                "is_dlc": True,
                "main_story_hours": 7,
                "requires_base_game": True,
            }]
        }), encoding="utf-8")
        (editorial / "xbox-catalogue-playtime.json").write_text(json.dumps({
            "games": [{
                "name": "Example Game",
                "year": 2025,
                "main_story_hours": 10,
            }, {
                "name": "Example Expansion",
                "year": 2024,
                "main_story_hours": 6,
                "is_dlc": True,
            }]
        }), encoding="utf-8")
        for locale in ("lt", "en", "de", "fr", "es"):
            desc_key = "description_en" if locale == "en" else "description"
            games = {"Example Game": {desc_key: "Existing translation"}} if locale == "en" else {}
            (editorial / f"xbox-game-pass-ultimate-{locale}-descriptions.json").write_text(
                json.dumps({"locale": locale, "games": games}), encoding="utf-8"
            )
        (editorial / "xbox-catalogue-dlc-index.json").write_text(json.dumps({
            "schema_version": 1,
            "records": [],
        }), encoding="utf-8")

    def test_migration_splits_shared_overlay_by_domain_without_overwriting_existing_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_fixture(root)
            result = migrate(root)
            self.assertEqual(result["status"], "migrated")
            self.assertEqual(result["migrated_games"], 1)

            editorial = root / "data" / "editorial"
            metadata = json.loads((editorial / "xbox-catalogue-local-metadata.json").read_text(encoding="utf-8"))
            meta = metadata["games"][0]
            self.assertEqual(meta["game_modes"], ["Single-Player"])
            self.assertNotIn("description", meta)
            self.assertNotIn("developer", meta)
            self.assertNotIn("main_story_hours", meta)
            explicit_dlc_meta = next(row for row in metadata["games"] if row["name"] == "Example Expansion")
            self.assertTrue(explicit_dlc_meta["is_dlc"])
            self.assertNotIn("main_story_hours", explicit_dlc_meta)

            playtime = json.loads((editorial / "xbox-catalogue-playtime.json").read_text(encoding="utf-8"))
            time_row = playtime["games"][0]
            self.assertEqual(time_row["main_story_hours"], 10)
            self.assertEqual(time_row["main_plus_extras_hours"], 32)
            self.assertEqual(time_row["completionist_hours"], 55)
            self.assertEqual(time_row["playtime_source_url"], "https://example.com/time")
            self.assertEqual(time_row["playtime_confidence"], "high")
            dlc_time_row = next(row for row in playtime["games"] if row["name"] == "Example Expansion")
            self.assertTrue(dlc_time_row["is_dlc"])
            self.assertEqual(dlc_time_row["main_story_hours"], 6)

            lt = json.loads((editorial / "xbox-game-pass-ultimate-lt-descriptions.json").read_text(encoding="utf-8"))
            en = json.loads((editorial / "xbox-game-pass-ultimate-en-descriptions.json").read_text(encoding="utf-8"))
            self.assertEqual(lt["games"]["Example Game"]["description"], "Lietuviškas aprašymas")
            self.assertEqual(en["games"]["Example Game"]["description_en"], "Existing translation")

            dlc_index = json.loads((editorial / "xbox-catalogue-dlc-index.json").read_text(encoding="utf-8"))
            example_expansion = next(row for row in dlc_index["records"] if row["name"] == "Example Expansion")
            self.assertTrue(example_expansion["is_dlc"])
            self.assertEqual(example_expansion["canonical_content_id"], "dlc:example-expansion-2024")
            manifest = json.loads((editorial / "manual-enrichment-migration-manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["source_sha256"])

    def test_migration_is_idempotent_and_freezes_the_old_overlay(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_fixture(root)
            first = migrate(root)
            second = migrate(root)
            self.assertEqual(first["source_sha256"], second["source_sha256"])
            self.assertEqual(second["status"], "already migrated")

            overlay = root / "data" / "editorial" / "manual-game-enrichment.json"
            payload = json.loads(overlay.read_text(encoding="utf-8"))
            payload["games"]["AAAA1111AAAA"]["fields"]["game_modes"] = ["Changed"]
            overlay.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "changed after its one-time migration"):
                migrate(root)


if __name__ == "__main__":
    unittest.main()
