import unittest

from microsoft_compat import build_catalog, build_upcoming_feed, build_added_dates_index
from microsoft_sync import validate_outputs
from microsoft_catalog import PLAN_ORDER


class MicrosoftProductionPipelineTests(unittest.TestCase):
    def fixture(self):
        counts = {plan: (1 if plan == "ultimate" else 0) for plan in PLAN_ORDER}
        product = {
            "ProductTitle": "Example Game",
            "ProductDescriptionShort": "Microsoft verified product description",
            "ProductType": "Game",
            "AvailablePlatforms": ["XboxSeriesX", "PC"],
            "LocalizedCategories": ["Action"],
            "Image_Poster": {"URL": "https://images.example.test/example.jpg"},
            "Screenshots": [{"URL": "https://images.example.test/example-shot.jpg"}],
            "PassMetadataByPassProductId": {},
        }
        source_game = {
            "product_id": "GAME000001",
            "name": "Example Game",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
        }
        snapshot = {
            "source": "Microsoft Xbox Game Pass public catalog",
            "market": "US",
            "language": "en-US",
            "updated_at": "2026-12-24T00:00:00+00:00",
            "service_counts": counts,
            "games": [source_game],
            "upcoming_games": [],
            "products": {"GAME000001": product},
        }
        previous = {
            "source": "Previous published catalogue",
            "games": [{
                "name": "Example Game",
                "url": "https://gamescriptions.com/game/old-id",
                "plans": ["ultimate"],
                "description": "Microsoft verified product description",
                "plan_added_dates": {"ultimate": "Dec 1, 2025"},
                "plan_added_date_sources": {
                    "ultimate": "https://gamescriptions.com/subscription/service/xbox_ultimate"
                },
            }],
            "service_pages": {},
            "addition_date_coverage": {},
        }
        upcoming = build_upcoming_feed(snapshot, previous)
        catalog = build_catalog(snapshot, previous, upcoming)
        return snapshot, previous, catalog, upcoming

    def test_pipeline_outputs_are_microsoft_backed_and_validated(self):
        snapshot, _, catalog, upcoming = self.fixture()
        result = validate_outputs(snapshot, catalog, upcoming)
        self.assertEqual(result["game_count"], 1)
        self.assertEqual(catalog["source"], "Microsoft Xbox Game Pass public catalog")
        self.assertIn("www.xbox.com", catalog["games"][0]["url"])
        self.assertEqual(catalog["games"][0]["description"], "Microsoft verified product description")
        self.assertEqual(catalog["games"][0]["plan_added_dates"], {})
        self.assertEqual(build_added_dates_index(catalog)["games"], {})

    def test_pipeline_validates_related_game_ids_against_microsoft(self):
        snapshot, previous, _, upcoming = self.fixture()
        second_product = {
            "ProductTitle": "Related Game",
            "ProductDescriptionShort": "Second Microsoft product description",
            "ProductType": "Game",
            "AvailablePlatforms": ["XboxSeriesX"],
            "LocalizedCategories": ["Adventure"],
            "Image_Poster": {"URL": "https://images.example.test/related.jpg"},
            "Screenshots": [{"URL": "https://images.example.test/related-shot.jpg"}],
            "PassMetadataByPassProductId": {},
        }
        second_game = {
            "product_id": "GAME000002",
            "name": "Related Game",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
        }
        snapshot["games"].append(second_game)
        snapshot["products"]["GAME000001"]["RelatedProducts"] = [{"ProductId": "GAME000002"}]
        snapshot["products"]["GAME000002"] = second_product
        snapshot["service_counts"]["ultimate"] = 2
        catalog = build_catalog(snapshot, previous, upcoming)

        result = validate_outputs(snapshot, catalog, upcoming)
        self.assertEqual(result["game_count"], 2)
        first = next(row for row in catalog["games"] if row["product_id"] == "GAME000001")
        self.assertEqual(first["related_games"][0]["product_id"], "GAME000002")

        first["related_games"][0]["product_id"] = "UNKNOWN"
        with self.assertRaisesRegex(RuntimeError, "Related-game Product ID"):
            validate_outputs(snapshot, catalog, upcoming)

    def test_pipeline_rejects_mismatched_plan_counts(self):
        snapshot, _, catalog, upcoming = self.fixture()
        catalog["service_counts"]["ultimate"] = 0
        with self.assertRaisesRegex(RuntimeError, "Plan counts differ"):
            validate_outputs(snapshot, catalog, upcoming)

    def test_pipeline_rejects_legacy_source_links(self):
        snapshot, _, catalog, upcoming = self.fixture()
        catalog["games"][0]["url"] = "https://gamescriptions.com/game/legacy"
        with self.assertRaisesRegex(RuntimeError, "Non-Microsoft game URL"):
            validate_outputs(snapshot, catalog, upcoming)

    def test_official_upcoming_feed_does_not_copy_old_forecasts(self):
        snapshot, previous, _, _ = self.fixture()
        previous["upcoming_games"] = [{"name": "Old forecast", "description": "Not Microsoft-confirmed"}]
        upcoming = build_upcoming_feed(snapshot, previous)
        self.assertEqual(upcoming["count"], 0)
        self.assertEqual(upcoming["games"], [])
        self.assertEqual(upcoming["source"], "Microsoft Xbox Game Pass public catalog")


if __name__ == "__main__":
    unittest.main()
