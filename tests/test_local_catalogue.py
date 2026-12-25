import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import local_catalogue

from local_catalogue import (
    apply_manual_enrichment,
    build_manual_editorial_outputs,
    merge_local_catalogue,
    build_active_dlc_catalogue,
    validate_dlc_catalogue,
    validate_local_database,
)


class LocalCatalogueTests(unittest.TestCase):
    def make_catalogue(self, games):
        counts = {"essential": 0, "pc": 0, "premium": 0, "ultimate": 0, "ea_play": 0, "ubisoft_classics": 0}
        for game in games:
            for plan in game.get("plans", []):
                counts[plan] += 1
        return {
            "source": "Microsoft Xbox Game Pass public catalog",
            "updated_at": "2026-12-25T00:00:00+00:00",
            "service_counts": counts,
            "game_count_unique": len(games),
            "games": games,
        }

    def game(self, pid, name, plans=None, **extra):
        value = {
            "product_id": pid,
            "source_product_ids": [pid],
            "name": name,
            "url": f"https://www.xbox.com/en-US/games/store/{name.lower().replace(' ', '-')}/{pid}",
            "plans": list(plans or ["ultimate"]),
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
            "plan_added_dates": {},
            "leaving_dates": {},
            "genres": ["Action"],
            "platforms": ["Xbox Series X|S"],
            "release_date": "2025-01-01",
            "year": 2025,
        }
        value.update(extra)
        return value

    def test_bootstrap_and_sync_preserve_all_local_editorial_fields(self):
        previous = self.make_catalogue([
            self.game(
                "AAAA1111AAAA",
                "Example Game",
                playtime_category="Long Adventure",
                playtime_hours="40-55 Hours",
                main_story_hours="35",
                completionist_hours="75",
                description="Locally written description",
                game_modes=["Single-Player", "Co-Op"],
                trailer_url="https://video.example/trailer",
                community_rating=4.5,
                localized_descriptions={"lt": "Lietuviškas tekstas", "de": "Deutscher Text"},
                is_dlc=False,
                local_notes="Do not overwrite this note",
                manual={"reviewed": True},
            )
        ])
        fresh = self.make_catalogue([
            self.game(
                "AAAA1111AAAA",
                "Example Game",
                plans=["pc", "ultimate"],
                description="New provider description",
                genres=[],
                platforms=[],
            ),
            self.game("BBBB2222BBBB", "New Game", plans=["ultimate"]),
        ])

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            merged, db = merge_local_catalogue(fresh, previous, path, "2026-12-25T01:00:00+00:00")

            self.assertEqual(len(merged["games"]), 2)
            preserved = next(x for x in merged["games"] if x["product_id"] == "AAAA1111AAAA")
            self.assertEqual(preserved["playtime_category"], "Long Adventure")
            self.assertEqual(preserved["playtime_hours"], "40-55 Hours")
            self.assertEqual(preserved["main_story_hours"], "35")
            self.assertEqual(preserved["completionist_hours"], "75")
            self.assertEqual(preserved["description"], "New provider description")
            self.assertEqual(preserved["game_modes"], ["Single-Player", "Co-Op"])
            self.assertEqual(preserved["trailer_url"], "https://video.example/trailer")
            self.assertEqual(preserved["community_rating"], 4.5)
            self.assertEqual(preserved["localized_descriptions"]["lt"], "Lietuviškas tekstas")
            self.assertEqual(preserved["localized_descriptions"]["de"], "Deutscher Text")
            self.assertEqual(preserved["local_notes"], "Do not overwrite this note")
            self.assertEqual(preserved["manual"], {"reviewed": True})
            self.assertEqual(preserved["plans"], ["pc", "ultimate"])
            self.assertEqual(preserved["genres"], [])
            self.assertEqual(preserved["platforms"], [])
            stats = validate_local_database(db)
            self.assertEqual(stats["game_records"], 2)
            self.assertEqual(stats["active_game_records"], 2)

            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["games"]["AAAA1111AAAA"]["data"]["playtime_hours"], "40-55 Hours")

    def test_only_active_microsoft_durable_products_are_active_dlc(self):
        title = "Dishonored: Death of the Outsider"
        game = self.game("GAME-1", title, plans=["ultimate"], product_type="Game")
        fresh = self.make_catalogue([game])
        fresh["dlc_products"] = [{
            "product_id": "DLC-1",
            "source_product_ids": ["DLC-1"],
            "product_type": "Durable",
            "name": "Example Expansion",
            "url": "https://www.xbox.com/en-US/games/store/example-expansion/DLC-1",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
            "genres": ["Action"],
            "platforms": ["Xbox Series X|S"],
            "base_game_product_id": None,
            "base_game_name": None,
            "base_game_url": None,
            "base_game_link_status": "unresolved",
        }]
        previous = {
            "source": "Previous published catalogue",
            "games": [],
            "service_pages": {},
            "addition_date_coverage": {},
        }

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            merged, db = merge_local_catalogue(
                fresh, previous, path, "2026-12-25T02:00:00+00:00"
            )

            self.assertEqual(len(merged["games"]), 1)
            self.assertEqual(merged["games"][0]["product_id"], "GAME-1")
            self.assertEqual(merged["games"][0]["name"], title)
            self.assertIn("microsoft-durable:DLC-1", db["dlc"])
            self.assertEqual(db["dlc"]["microsoft-durable:DLC-1"]["availability"]["is_current"], True)

            feed = build_active_dlc_catalogue(db)
            self.assertEqual(feed["count"], 1)
            self.assertEqual(feed["products"][0]["product_id"], "DLC-1")
            self.assertEqual(validate_dlc_catalogue(feed, db)["active_dlc_count"], 1)
            self.assertEqual(validate_local_database(db)["active_dlc_records"], 1)

            # A later complete Microsoft snapshot without this Durable product
            # retains the DB record for history, but removes it from the active feed.
            fresh_again = self.make_catalogue([game])
            fresh_again["dlc_products"] = []
            _, db_again = merge_local_catalogue(
                fresh_again, merged, path, "2026-12-26T02:00:00+00:00"
            )
            retained = db_again["dlc"]["microsoft-durable:DLC-1"]
            self.assertFalse(retained["availability"]["is_current"])
            inactive_feed = build_active_dlc_catalogue(db_again)
            self.assertEqual(inactive_feed["count"], 0)
            self.assertEqual(validate_local_database(db_again)["dlc_records"], 4)

    def test_manual_overlay_applies_playtime_descriptions_fields_and_dlc(self):
        pid = "AAAA1111AAAA"
        db = {
            "games": {
                pid: {
                    "product_id": pid,
                    "data": {"name": "Example Game", "plans": ["ultimate"]},
                }
            },
            "dlc": {},
            "manual_records": {},
        }
        catalog = {
            "games": [
                {"product_id": pid, "name": "Example Game", "plans": ["ultimate"]}
            ]
        }
        overlay = {
            "updated_at": "2026-12-25T10:00:00+00:00",
            "games": {
                pid: {
                    "playtime": {
                        "main_story_hours": 20,
                        "main_plus_extras_hours": 32,
                        "completionist_hours": 55,
                        "estimate_type": "HowLongToBeat average",
                        "source_url": "https://howlongtobeat.com/game/123",
                        "confidence": "High",
                    },
                    "descriptions": {
                        "lt": "Lietuviškas redakcinis aprašymas.",
                        "en": "English editorial description.",
                    },
                    "fields": {
                        "game_modes": ["Single-Player", "Co-Op"],
                        "game_style": ["Action RPG"],
                        "seo": {"title": "Example Game – Game Pass"},
                    },
                    "dlc": [{
                        "name": "Example Expansion",
                        "slug": "example-expansion",
                        "url": "https://example.com/dlc",
                        "requires_base_game": True,
                        "standalone_expansion": False,
                    }],
                }
            },
        }
        summary = apply_manual_enrichment(catalog, db, overlay)
        row = catalog["games"][0]
        self.assertEqual(summary["manual_game_records"], 1)
        self.assertEqual(row["main_story_hours"], 20)
        self.assertEqual(row["completionist_hours"], 55)
        self.assertEqual(row["playtime_hours"], "20-55 Hours")
        self.assertEqual(row["localized_descriptions"]["lt"], "Lietuviškas redakcinis aprašymas.")
        self.assertEqual(row["localized_descriptions"]["en"], "English editorial description.")
        self.assertEqual(row["game_modes"], ["Single-Player", "Co-Op"])
        self.assertEqual(row["seo"]["title"], "Example Game – Game Pass")
        self.assertEqual(row["dlc"][0]["canonical_content_id"], "manual-dlc:example-expansion")
        self.assertEqual(db["dlc"]["manual-dlc:example-expansion"]["base_game_id"], pid)
        self.assertEqual(db["manual_records"][pid]["playtime"]["main_story_hours"], 20)

    def test_manual_overlay_cannot_change_microsoft_owned_fields(self):
        pid = "AAAA1111AAAA"
        db = {
            "games": {pid: {"product_id": pid, "data": {"name": "Example Game"}}},
            "dlc": {},
            "manual_records": {},
        }
        catalog = {"games": [{"product_id": pid, "name": "Example Game", "plans": ["ultimate"]}]}
        with self.assertRaisesRegex(RuntimeError, "not editable"):
            apply_manual_enrichment(
                catalog,
                db,
                {"games": {pid: {"fields": {"plans": ["pc"]}}}},
            )

    def test_manual_overlay_rejects_unknown_game_product_id(self):
        db = {"games": {}, "dlc": {}, "manual_records": {}}
        catalog = {"games": []}
        with self.assertRaisesRegex(RuntimeError, "unknown product ID"):
            apply_manual_enrichment(
                catalog,
                db,
                {"games": {"AAAA1111AAAA": {"playtime": {"main_story_hours": 12}}}},
            )

    def test_manual_overlay_renders_existing_playtime_locales_and_dlc_assets(self):
        pid = "AAAA1111AAAA"
        db = {
            "games": {
                pid: {
                    "product_id": pid,
                    "data": {"name": "Example Game", "year": 2025},
                }
            },
            "dlc": {},
            "manual_records": {},
        }
        overlay = {
            "updated_at": "2026-12-25T10:00:00+00:00",
            "games": {
                pid: {
                    "name": "Example Game",
                    "playtime": {"main_story_hours": 20, "completionist_hours": 55},
                    "descriptions": {
                        "lt": "Lietuviškai",
                        "en": "English",
                        "de": "Deutsch",
                        "fr": "Français",
                        "es": "Español",
                    },
                    "dlc": [{
                        "name": "Example Expansion",
                        "slug": "example-expansion",
                        "url": "https://example.com/dlc",
                        "requires_base_game": True,
                        "standalone_expansion": False,
                    }],
                }
            },
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            editorial = root / "data" / "editorial"
            editorial.mkdir(parents=True)
            (editorial / "xbox-catalogue-playtime.json").write_text(
                json.dumps({"games": [{"name": "Existing Game", "main_story_hours": 10}]}),
                encoding="utf-8",
            )
            (editorial / "xbox-catalogue-dlc-index.json").write_text(
                json.dumps({"records": []}), encoding="utf-8"
            )
            files = {
                "lt": "xbox-game-pass-ultimate-lt-descriptions.json",
                "en": "xbox-game-pass-ultimate-en-descriptions.json",
                "de": "xbox-game-pass-ultimate-de-descriptions.json",
                "fr": "xbox-game-pass-ultimate-fr-descriptions.json",
                "es": "xbox-game-pass-ultimate-es-descriptions.json",
            }
            for locale, filename in files.items():
                (editorial / filename).write_text(
                    json.dumps({"locale": locale, "games": {}}), encoding="utf-8"
                )
            with patch.object(local_catalogue, "ROOT", root):
                outputs = build_manual_editorial_outputs(db, overlay)
            self.assertEqual(len(outputs), 7)
            playtime = json.loads(outputs[editorial / "xbox-catalogue-playtime.json"])
            self.assertEqual(len(playtime["games"]), 2)
            self.assertEqual(playtime["games"][-1]["main_story_hours"], 20)
            for locale, filename in files.items():
                payload = json.loads(outputs[editorial / filename])
                desc_key = "description_en" if locale == "en" else "description"
                self.assertEqual(payload["games"]["Example Game"][desc_key], overlay["games"][pid]["descriptions"][locale])
            dlc_index = json.loads(outputs[editorial / "xbox-catalogue-dlc-index.json"])
            self.assertEqual(dlc_index["records"][0]["base_game_id"], pid)

    def test_candidate_can_be_validated_without_persisting_database(self):
        previous = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        fresh = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            merged, candidate = merge_local_catalogue(fresh, previous, path, persist=False)
            self.assertEqual(len(merged["games"]), 1)
            self.assertEqual(validate_local_database(candidate)["active_game_records"], 1)
            self.assertFalse(path.exists())

    def test_games_missing_from_microsoft_are_retained_not_deleted(self):
        previous = self.make_catalogue([
            self.game(
                "AAAA1111AAAA",
                "Removed Game",
                playtime_hours="12-15 Hours",
                manual={"curated": True},
            )
        ])
        fresh = self.make_catalogue([self.game("BBBB2222BBBB", "Current Game")])

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            _, db = merge_local_catalogue(fresh, previous, path, "2026-12-25T02:00:00+00:00")
            removed = db["games"]["AAAA1111AAAA"]
            self.assertFalse(removed["availability"]["is_current"])
            self.assertEqual(removed["availability"]["status"], "not_currently_in_game_pass")
            self.assertEqual(removed["data"]["playtime_hours"], "12-15 Hours")
            self.assertEqual(removed["data"]["manual"], {"curated": True})
            self.assertIn("AAAA1111AAAA", db["games"])

    def test_manual_dlc_labels_do_not_create_active_game_pass_dlc(self):
        previous = self.make_catalogue([
            self.game("AAAA1111AAAA", "Example Game"),
        ])
        fresh = self.make_catalogue([
            self.game("AAAA1111AAAA", "Example Game"),
            self.game(
                "DLC99999AAAA",
                "Dishonored: Death of the Outsider",
                playtime_hours="6-7 Hours",
                is_dlc=True,
                product_type="Game",
            ),
        ])
        fresh["dlc_products"] = []
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            storefront, db = merge_local_catalogue(
                fresh, previous, path, "2026-12-25T05:00:00+00:00"
            )
            self.assertEqual(
                {game["name"] for game in storefront["games"]},
                {"Example Game", "Dishonored: Death of the Outsider"},
            )
            self.assertEqual(storefront["service_counts"]["ultimate"], 2)
            self.assertEqual(storefront["game_count_unique"], 2)
            dlc = db["dlc"]["dlc:dishonored-death-of-the-outsider-2017"]
            self.assertFalse((dlc.get("availability") or {}).get("is_current", False))
            self.assertNotIn("DLC99999AAAA", [
                row.get("product_id") for row in build_active_dlc_catalogue(db)["products"]
            ])
            from local_catalogue import validate_storefront_catalogue
            self.assertEqual(validate_storefront_catalogue(storefront)["storefront_game_count"], 2)

    def test_only_active_durable_products_are_filtered_from_upcoming(self):
        previous = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        fresh = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        from local_catalogue import filter_dlc_from_upcoming
        with tempfile.TemporaryDirectory() as temp:
            _, db = merge_local_catalogue(
                fresh, previous, Path(temp) / "catalogue.local.json",
                "2026-12-25T05:30:00+00:00"
            )
            db["dlc"]["microsoft-durable:DLC99999"] = {
                "canonical_content_id": "microsoft-durable:DLC99999",
                "product_id": "DLC99999",
                "name": "Microsoft Durable Expansion",
                "entity_type": "dlc",
                "is_game": False,
                "is_dlc": True,
                "microsoft_product_type": "Durable",
                "availability": {
                    "status": "active", "is_current": True, "plans": ["ultimate"]
                },
                "data": {"product_id": "DLC99999", "name": "Microsoft Durable Expansion", "product_type": "Durable"},
            }
            upcoming = {
                "count": 2,
                "games": [
                    {"product_id": "DLC99999", "name": "Microsoft Durable Expansion"},
                    {"product_id": "OTHER99999", "name": "Dishonored: Death of the Outsider"},
                ]
            }
            result = filter_dlc_from_upcoming(upcoming, db)
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["games"][0]["name"], "Dishonored: Death of the Outsider")
            self.assertEqual(result["local_classification"]["excluded_dlc_count"], 1)

    def test_dlc_collection_is_kept_separate_from_game_collection(self):
        previous = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        fresh = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            _, db = merge_local_catalogue(fresh, previous, path, "2026-12-25T03:00:00+00:00")
            db["dlc"]["dlc-1"] = {
                "entity_type": "dlc",
                "name": "Example Expansion",
                "base_game_product_id": "AAAA1111AAAA",
                "manual": {"reviewed": True},
            }
            stats = validate_local_database(db)
            self.assertEqual(stats["dlc_records"], 4)
            self.assertEqual(stats["game_records"], 1)
            self.assertIn("dlc:dishonored-death-of-the-outsider-2017", db["dlc"])
            self.assertIn("dlc-1", db["dlc"])

    def test_microsoft_non_game_products_are_stored_separately_from_games_and_dlc(self):
        previous = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        fresh = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            _, db = merge_local_catalogue(
                fresh,
                previous,
                path,
                "2026-12-25T02:30:00+00:00",
                non_game_products={"DLC99999": "Durable", "APP99999": "Application"},
                excluded_count=12,
            )
            stats = validate_local_database(db)
            self.assertEqual(stats["game_records"], 1)
            self.assertEqual(stats["dlc_records"], 3)
            self.assertEqual(stats["non_game_product_records"], 2)
            self.assertEqual(db["non_game_products"]["DLC99999"]["classification_status"], "needs_manual_classification")
            self.assertEqual(db["non_game_product_audit"]["excluded_count_reported"], 12)
            self.assertFalse(db["non_game_product_audit"]["sample_is_complete"])

    def test_empty_snapshot_is_refused_without_deleting_local_records(self):
        previous = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        empty = self.make_catalogue([])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            with self.assertRaisesRegex(RuntimeError, "empty Microsoft catalogue"):
                merge_local_catalogue(empty, previous, path)

    def test_ambiguous_title_does_not_collapse_two_local_editions(self):
        previous = self.make_catalogue([
            self.game("AAAA1111AAAA", "Example Game", year=2024),
            self.game("BBBB2222BBBB", "Example Game", year=2025),
        ])
        fresh = self.make_catalogue([
            self.game("CCCC3333CCCC", "Example Game", year=2026),
        ])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            merged, db = merge_local_catalogue(fresh, previous, path, "2026-12-25T04:00:00+00:00")
            self.assertEqual(merged["games"][0]["product_id"], "CCCC3333CCCC")
            self.assertIn("AAAA1111AAAA", db["games"])
            self.assertIn("BBBB2222BBBB", db["games"])
            self.assertIn("CCCC3333CCCC", db["games"])


if __name__ == "__main__":
    unittest.main()
