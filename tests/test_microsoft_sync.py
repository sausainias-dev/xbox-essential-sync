import unittest

from microsoft_compat import build_catalog, build_upcoming_feed, build_added_dates_index, build_dlc_feed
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
            "product_id": "PID-1",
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
            "products": {"PID-1": product},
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

    def test_dlc_feed_uses_only_microsoft_durable_membership(self):
        snapshot, previous, _, upcoming = self.fixture()
        snapshot["durable_products"] = [{
            "product_id": "DLC-1",
            "name": "Example Expansion",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
        }]
        snapshot["raw_products"] = {
            "DLC-1": {
                "ProductTitle": "Example Expansion",
                "ProductType": "Durable",
                "ProductDescriptionShort": "Official downloadable content.",
                "AvailablePlatforms": ["XboxSeriesX"],
                "Image_Poster": {"URL": "https://images.example.test/dlc.jpg"},
            }
        }
        snapshot["raw_membership"] = {"DLC-1": ["ultimate"]}
        catalog = build_catalog(snapshot, previous, upcoming)
        feed = build_dlc_feed(snapshot)

        self.assertEqual(feed["count"], 1)
        self.assertEqual(feed["products"][0]["product_type"], "Durable")
        self.assertFalse(feed["products"][0]["is_game"])
        self.assertTrue(feed["products"][0]["is_dlc"])
        self.assertIsNone(feed["products"][0]["base_game_product_id"])
        self.assertEqual(build_dlc_feed(snapshot)["products"], feed["products"])
        result = validate_outputs(snapshot, catalog, upcoming, feed)
        self.assertEqual(result["durable_dlc_count"], 1)

    def test_dlc_base_game_link_requires_explicit_microsoft_parent_product_id(self):
        snapshot, previous, _, upcoming = self.fixture()
        parent_id = snapshot["games"][0]["product_id"]
        snapshot["durable_products"] = [{
            "product_id": "DLC-1",
            "name": "Example Expansion",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
        }]
        snapshot["raw_products"] = {
            "DLC-1": {
                "ProductTitle": "Example Expansion",
                "ProductType": "Durable",
                "ParentProductId": parent_id,
            },
            parent_id: {
                "ProductTitle": "Example Base Game",
                "ProductType": "Game",
            },
        }
        snapshot["raw_membership"] = {"DLC-1": ["ultimate"]}
        feed = build_dlc_feed(snapshot)

        self.assertEqual(feed["products"][0]["base_game_product_id"], parent_id)
        self.assertEqual(feed["products"][0]["base_game_name"], "Example Base Game")
        self.assertEqual(feed["products"][0]["base_game_link_status"], "resolved")
        validate_outputs(snapshot, build_catalog(snapshot, previous, upcoming), upcoming, feed)

    def test_dlc_parent_link_is_not_resolved_to_a_non_game_product(self):
        snapshot, previous, _, upcoming = self.fixture()
        snapshot["durable_products"] = [{
            "product_id": "DLC-1",
            "name": "Example Expansion",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
        }]
        snapshot["raw_products"] = {
            "DLC-1": {
                "ProductTitle": "Example Expansion",
                "ProductType": "Durable",
                "BaseGameProductId": "APP-1",
            },
            "APP-1": {
                "ProductTitle": "Other Add-on",
                "ProductType": "Durable",
            },
        }
        snapshot["raw_membership"] = {"DLC-1": ["ultimate"]}
        feed = build_dlc_feed(snapshot)

        self.assertIsNone(feed["products"][0]["base_game_product_id"])
        self.assertEqual(feed["products"][0]["base_game_link_status"], "unresolved")

    def test_pipeline_rejects_dlc_without_active_game_pass_membership(self):
        snapshot, previous, _, upcoming = self.fixture()
        snapshot["durable_products"] = [{
            "product_id": "DLC-1", "name": "Example Expansion", "plans": ["ultimate"],
            "new_plans": [], "leaving_plans": [],
            "new_plan_order": {}, "leaving_plan_order": {},
        }]
        snapshot["raw_products"] = {
            "DLC-1": {"ProductTitle": "Example Expansion", "ProductType": "Durable"}
        }
        snapshot["raw_membership"] = {"DLC-1": ["ea_play"]}
        catalog = build_catalog(snapshot, previous, upcoming)
        with self.assertRaisesRegex(RuntimeError, "plan membership"):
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
