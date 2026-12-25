import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import local_catalogue

from local_catalogue import (
    apply_specialized_editorial_data,
    merge_local_catalogue as _merge_local_catalogue,
    validate_local_database,
)


def merge_local_catalogue(fresh_catalog, previous_catalog=None, db_path=None, now=None, **kwargs):
    """Test helper: explicitly seed a temporary DB before exercising a sync."""
    local_database = kwargs.pop("local_database", None)
    if local_database is None:
        if previous_catalog is None:
            raise AssertionError("Tests must provide a local DB seed or migration fixture.")
        local_database = local_catalogue.bootstrap_database(
            previous_catalog, db_path=db_path, persist=False
        )
    return _merge_local_catalogue(
        fresh_catalog,
        db_path=db_path,
        now=now,
        local_database=local_database,
        **kwargs,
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
            "plan_added_date_sources": {},
            "plan_added_date_precision": {},
            "plan_added_date_platforms": {},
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
                plan_added_dates={"ultimate": "2025-01-01"},
                leaving_dates={"ultimate": "2025-12-31"},
                plan_added_date_sources={"ultimate": "legacy manual"},
                plan_added_date_precision={"ultimate": "year"},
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
                trailer_url=None,
                gameplay_url=None,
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
            self.assertIsNone(preserved["trailer_url"])
            self.assertIsNone(preserved["gameplay_url"])
            self.assertEqual(preserved["community_rating"], 4.5)
            self.assertEqual(preserved["localized_descriptions"]["lt"], "Lietuviškas tekstas")
            self.assertEqual(preserved["localized_descriptions"]["de"], "Deutscher Text")
            self.assertEqual(preserved["local_notes"], "Do not overwrite this note")
            self.assertEqual(preserved["manual"], {"reviewed": True})
            self.assertEqual(preserved["plans"], ["pc", "ultimate"])
            self.assertEqual(preserved["genres"], [])
            self.assertEqual(preserved["platforms"], [])
            self.assertEqual(preserved["plan_added_dates"], {})
            self.assertEqual(preserved["leaving_dates"], {})
            self.assertEqual(preserved["plan_added_date_sources"], {})
            self.assertEqual(preserved["plan_added_date_precision"], {})
            stats = validate_local_database(db)
            self.assertEqual(stats["game_records"], 2)
            self.assertEqual(stats["active_game_records"], 2)

            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["games"]["AAAA1111AAAA"]["data"]["playtime_hours"], "40-55 Hours")

    def test_specialized_sources_use_product_ids_before_ambiguous_titles(self):
        first_id = "AAAA1111AAAA"
        second_id = "BBBB2222BBBB"
        duplicate_name = "Example Game"
        db = {
            "schema_version": 1,
            "games": {
                first_id: {
                    "product_id": first_id,
                    "data": {"product_id": first_id, "name": duplicate_name, "year": 2025},
                },
                second_id: {
                    "product_id": second_id,
                    "data": {"product_id": second_id, "name": duplicate_name, "year": 2025},
                },
            },
            "dlc": {},
            "non_game_products": {},
        }
        catalog = {
            "games": [
                {"product_id": first_id, "name": duplicate_name, "year": 2025},
                {"product_id": second_id, "name": duplicate_name, "year": 2025},
            ],
            "gamepass_dlc": [],
        }
        with tempfile.TemporaryDirectory() as temp:
            editorial = Path(temp)
            (editorial / "xbox-catalogue-playtime.json").write_text(
                json.dumps({"games": [{
                    "product_id": first_id,
                    "name": duplicate_name,
                    "year": 2025,
                    "main_story_hours": 20,
                    "playtime_source_label": "Verified source",
                    "source_record_type": "community_average",
                }]}),
                encoding="utf-8",
            )
            (editorial / "xbox-catalogue-local-metadata.json").write_text(
                json.dumps({"games": [{
                    "product_id": first_id,
                    "name": duplicate_name,
                    "year": 2025,
                    "game_modes": ["Single-Player", "Co-Op"],
                }]}),
                encoding="utf-8",
            )
            (editorial / "xbox-game-pass-ultimate-lt-descriptions.json").write_text(
                json.dumps({"games": {
                    duplicate_name: {
                        "product_id": first_id,
                        "description": "Lietuviškas aprašymas.",
                        "editorial_provenance": {
                            "source_url": "https://example.test/source",
                            "last_verified": "2026-12-25",
                            "style": "Reviewed translation",
                        },
                    }
                }}),
                encoding="utf-8",
            )
            (editorial / "xbox-catalogue-dlc-index.json").write_text(
                json.dumps({"records": []}), encoding="utf-8"
            )
            summary = apply_specialized_editorial_data(catalog, db, editorial)

        first = db["games"][first_id]["data"]
        second = db["games"][second_id]["data"]
        self.assertEqual(first["main_story_hours"], 20)
        self.assertEqual(first["playtime_source_label"], "Verified source")
        self.assertEqual(first["source_record_type"], "community_average")
        self.assertEqual(first["game_modes"], ["Single-Player", "Co-Op"])
        self.assertEqual(first["localized_descriptions"]["lt"], "Lietuviškas aprašymas.")
        self.assertEqual(
            first["localized_description_sources"]["lt"]["source_url"],
            "https://example.test/source",
        )
        self.assertNotIn("main_story_hours", second)
        self.assertNotIn("localized_descriptions", second)
        storefront_first = next(row for row in catalog["games"] if row["product_id"] == first_id)
        self.assertEqual(storefront_first["main_story_hours"], 20)
        self.assertEqual(storefront_first["game_modes"], ["Single-Player", "Co-Op"])
        self.assertEqual(summary["ambiguous_matches"], 0)

    def test_specialized_source_reports_already_matching_local_metadata(self):
        pid = "AAAA1111AAAA"
        metadata = {
            "product_id": pid,
            "name": "Example Game",
            "game_modes": ["Single-Player", "Co-Op"],
            "game_style": ["Action", "Fantasy"],
        }
        db = {
            "schema_version": 1,
            "games": {
                pid: {
                    "product_id": pid,
                    "data": {
                        "product_id": pid,
                        "name": "Example Game",
                        "year": 2025,
                        "game_modes": list(metadata["game_modes"]),
                        "game_style": list(metadata["game_style"]),
                    },
                }
            },
            "dlc": {},
            "non_game_products": {},
        }
        catalog = {
            "games": [{
                "product_id": pid,
                "name": "Example Game",
                "year": 2025,
                "game_modes": list(metadata["game_modes"]),
                "game_style": list(metadata["game_style"]),
            }],
            "gamepass_dlc": [],
        }

        with tempfile.TemporaryDirectory() as temp:
            editorial = Path(temp)
            (editorial / "xbox-catalogue-local-metadata.json").write_text(
                json.dumps({"games": [metadata]}), encoding="utf-8"
            )
            summary = apply_specialized_editorial_data(catalog, db, editorial)

        source = summary["sources"]["xbox-catalogue-local-metadata.json"]
        self.assertEqual(source["rows"], 1)
        self.assertEqual(source["matched_records"], 1)
        self.assertEqual(source["applied_values"], 0)
        self.assertEqual(source["unchanged_values"], 2)

    def test_specialized_sources_skip_ambiguous_legacy_title_matches(self):
        db = {
            "schema_version": 1,
            "games": {
                "AAAA1111AAAA": {
                    "product_id": "AAAA1111AAAA",
                    "data": {"product_id": "AAAA1111AAAA", "name": "Same Name", "year": 2025},
                },
                "BBBB2222BBBB": {
                    "product_id": "BBBB2222BBBB",
                    "data": {"product_id": "BBBB2222BBBB", "name": "Same Name", "year": 2025},
                },
            },
            "dlc": {},
            "non_game_products": {},
        }
        with tempfile.TemporaryDirectory() as temp:
            editorial = Path(temp)
            (editorial / "xbox-catalogue-playtime.json").write_text(
                json.dumps({"games": [{
                    "name": "Same Name",
                    "year": 2025,
                    "main_story_hours": 12,
                }]}),
                encoding="utf-8",
            )
            summary = apply_specialized_editorial_data(
                {"games": [], "gamepass_dlc": []}, db, editorial
            )
        self.assertEqual(summary["ambiguous_matches"], 1)
        self.assertNotIn("main_story_hours", db["games"]["AAAA1111AAAA"]["data"])
        self.assertNotIn("main_story_hours", db["games"]["BBBB2222BBBB"]["data"])

    def test_database_load_quarantines_unverified_legacy_dlc_without_deleting_it(self):
        legacy_key = "dlc:legacy-editorial-row"
        legacy_record = {
            "canonical_content_id": legacy_key,
            "name": "Legacy Expansion",
            "entity_type": "dlc",
            "is_dlc": True,
            "microsoft_product_ids": ["LEGACYID123"],
            "microsoft": {
                "product_id": "LEGACYID123",
                "name": "Legacy Expansion",
            },
            "former_game_records": {"LEGACYID123": {"data": {"name": "Legacy Expansion"}}},
            "availability": {
                "status": "active",
                "is_current": True,
                "plans": ["ultimate"],
                "first_imported_at": "2026-12-24T00:00:00+00:00",
                "last_seen_at": "2026-12-25T00:00:00+00:00",
            },
        }
        verified_record = {
            "canonical_content_id": "microsoft-dlc:VERIFIED123",
            "product_id": "VERIFIED123",
            "name": "Verified Expansion",
            "entity_type": "dlc",
            "is_game": False,
            "is_dlc": True,
            "microsoft_product_type": "Durable",
            "microsoft": {
                "product_id": "VERIFIED123",
                "name": "Verified Expansion",
            },
            "availability": {
                "status": "active",
                "is_current": True,
                "plans": ["ultimate"],
                "first_imported_at": "2026-12-24T00:00:00+00:00",
                "last_seen_at": "2026-12-25T00:00:00+00:00",
            },
        }
        database = {
            "schema_version": 1,
            "games": {},
            "dlc": {
                legacy_key: legacy_record,
                "microsoft-dlc:VERIFIED123": verified_record,
            },
            "non_game_products": {},
        }

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            path.write_text(json.dumps(database), encoding="utf-8")

            loaded = local_catalogue.load_local_database(path)
            legacy = loaded["dlc"][legacy_key]
            self.assertFalse(legacy["availability"]["is_current"])
            self.assertEqual(legacy["availability"]["status"], "unverified")
            self.assertEqual(legacy["availability"]["plans"], [])
            self.assertEqual(
                legacy["legacy_unverified_availability"]["plans"], ["ultimate"]
            )
            self.assertEqual(legacy["microsoft_product_ids"], ["LEGACYID123"])
            self.assertIn("former_game_records", legacy)
            self.assertEqual(
                legacy["eligibility_status"], "awaiting_microsoft_confirmation"
            )
            self.assertTrue(
                loaded["dlc"]["microsoft-dlc:VERIFIED123"]["availability"]["is_current"]
            )
            self.assertEqual(validate_local_database(loaded)["dlc_records"], 2)

            # A second load must not overwrite the original quarantined evidence.
            loaded_again = local_catalogue.load_local_database(path)
            self.assertEqual(
                loaded_again["dlc"][legacy_key]["legacy_unverified_availability"],
                legacy["legacy_unverified_availability"],
            )
            self.assertEqual(
                local_catalogue._quarantine_unverified_legacy_dlc(loaded_again), 0
            )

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

    def test_only_microsoft_listed_durable_gamepass_dlc_is_published(self):
        previous = self.make_catalogue([
            self.game("AAAA1111AAAA", "Example Game"),
        ])
        fresh = self.make_catalogue([
            self.game("AAAA1111AAAA", "Example Game"),
        ])
        fresh["gamepass_dlc"] = [{
            "product_id": "DLC99999AAAA",
            "name": "Example Expansion",
            "plans": ["ultimate"],
            "product_type": "Durable",
            "microsoft_product_type": "Durable",
            "base_game_product_id": "AAAA1111AAAA",
            "base_game_name": "Example Game",
            "entity_type": "dlc",
            "is_dlc": True,
        }]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalogue.local.json"
            storefront, db = merge_local_catalogue(
                fresh, previous, path, "2026-12-25T05:00:00+00:00"
            )
            self.assertEqual([game["name"] for game in storefront["games"]], ["Example Game"])
            self.assertEqual(storefront["service_counts"]["ultimate"], 1)
            self.assertEqual(storefront["game_count_unique"], 1)
            self.assertEqual(len(storefront["gamepass_dlc"]), 1)
            self.assertEqual(storefront["gamepass_dlc"][0]["product_id"], "DLC99999AAAA")
            record = db["dlc"]["microsoft-dlc:DLC99999AAAA"]
            self.assertTrue(record["availability"]["is_current"])
            self.assertEqual(record["microsoft_product_type"], "Durable")
            self.assertEqual(record["base_game_product_id"], "AAAA1111AAAA")
            self.assertEqual(record["base_game_name"], "Example Game")
            self.assertNotIn(
                "DLC99999AAAA",
                [row.get("product_id") for row in db["games"].values()],
            )
            from local_catalogue import validate_storefront_catalogue
            self.assertEqual(validate_storefront_catalogue(storefront)["storefront_game_count"], 1)

    def test_only_active_microsoft_durable_product_ids_are_filtered_from_upcoming(self):
        previous = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        fresh = self.make_catalogue([self.game("AAAA1111AAAA", "Example Game")])
        from local_catalogue import filter_dlc_from_upcoming
        with tempfile.TemporaryDirectory() as temp:
            _, db = merge_local_catalogue(
                fresh, previous, Path(temp) / "catalogue.local.json",
                "2026-12-25T05:30:00+00:00"
            )
            db["dlc"]["microsoft-durable:DLC99999"] = {
                "product_id": "DLC99999",
                "microsoft_product_ids": ["DLC99999"],
                "microsoft_product_type": "Durable",
                "availability": {
                    "is_current": True,
                    "plans": ["ultimate"],
                },
                "name": "Microsoft Durable Expansion",
            }
            upcoming = {
                "count": 3,
                "games": [
                    {"product_id": "DLC99999", "name": "Microsoft Durable Expansion"},
                    {"product_id": "OTHER99999", "name": "Microsoft Durable Expansion"},
                    {"name": "An Upcoming Game"},
                ]
            }
            result = filter_dlc_from_upcoming(upcoming, db)
            self.assertEqual(result["count"], 2)
            self.assertEqual(
                [game.get("product_id") for game in result["games"]],
                ["OTHER99999", None],
            )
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
