import unittest

from microsoft_compat import (
    _display_date, _platforms, build_added_dates_index, build_catalog, build_upcoming_feed,
)


class MicrosoftCompatTests(unittest.TestCase):

    def test_build_dlc_catalog_keeps_durable_products_separate_and_preserves_facts(self):
        from microsoft_compat import build_dlc_catalog

        snapshot = {
            "language": "en-US",
            "durable_products": [{
                "product_id": "DLC000000001",
                "name": "Example Expansion",
                "plans": ["ultimate"],
                "base_game_product_id": "GAME000000001",
                "base_game_name": "Example Game",
                "microsoft_parent_product_id": "GAME000000001",
                "relationship_source": "ParentProductId",
                "_microsoft_product": {
                    "ProductTitle": "Example Expansion",
                    "ProductType": "Durable",
                    "AvailablePlatforms": ["XboxSeriesX"],
                    "ApproximateSizeInBytes": 1000,
                    "ContentRating": {"RatingSystem": "PEGI", "RatingValue": "16"},
                },
            }],
        }
        rows = build_dlc_catalog(snapshot)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["entity_type"], "dlc")
        self.assertTrue(rows[0]["is_dlc"])
        self.assertEqual(rows[0]["product_type"], "Durable")
        self.assertEqual(rows[0]["base_game_product_id"], "GAME000000001")
        self.assertEqual(rows[0]["base_game_name"], "Example Game")
        self.assertEqual(rows[0]["approximate_size_in_bytes"], 1000)
        self.assertEqual(rows[0]["content_rating"]["RatingValue"], "16")

    def test_platform_names_match_site_contract(self):
        self.assertEqual(_platforms({"AvailablePlatforms": ["XboxSeriesX", "XboxOne", "PC", "XCloud"]}),
            ["Xbox Series X|S", "Xbox One", "PC (Microsoft Windows)", "Cloud Gaming"])

    def test_tba_release_dates_are_not_fabricated(self):
        self.assertIsNone(_display_date("9998-12-30T00:00:00Z"))
        self.assertIsNone(_display_date("not-a-date"))
        self.assertEqual(_display_date("2026-12-24T00:00:00Z"), "Dec 24, 2026")

    def test_existing_schema_and_counts_are_preserved(self):
        counts = {"essential": 1, "pc": 1, "premium": 1, "ultimate": 1, "ea_play": 0, "ubisoft_classics": 0}
        snapshot = {
            "market": "US", "language": "en-US", "updated_at": "2026-12-24T00:00:00+00:00",
            "service_counts": counts,
            "products": {"PID1": {
                "ProductTitle": "Test Game",
                "ProductDescriptionShort": "Microsoft verified product description",
                "ProductType": "Game",
                "AvailablePlatforms": ["PC"],
                "OriginalReleaseDate": "2025-01-02T00:00:00Z",
                "Image_Poster": {"URL": "https://images.example/poster.jpg"},
                "Image_Hero": {"URL": "https://images.example/hero.jpg"},
                "Image_TitledHero": {"URL": "https://images.example/titled.jpg"},
                "Screenshots": [{"URL": "https://images.example/screenshot.jpg"}],
                "Trailers": [{"TrailerUrl": "https://video.example/trailer.mp4"}],
                "ApproximateSizeInBytes": 123456789,
                "ContentRating": {"RatingSystem": "PEGI", "RatingValue": "18"},
            }},
            "games": [{"product_id": "PID1", "name": "Test Game", "plans": ["essential", "pc", "premium", "ultimate"], "new_plans": [], "leaving_plans": [], "new_plan_order": {}, "leaving_plan_order": {}}],
            "upcoming_games": [],
        }
        old = {
            "source": "Previous published catalogue", "updated_at": "2026-12-22",
            "service_counts": counts,
            "games": [{
                "name": "Test Game", "year": 2025, "url": "https://gamescriptions.com/game/123",
                "plans": ["essential", "pc", "premium", "ultimate"],
                "description": "Previously curated description",
                "plan_added_dates": {"ultimate": "Dec 1, 2025"},
                "plan_added_date_sources": {"ultimate": "https://gamescriptions.com/subscription/service/xbox_ultimate"},
            }],
            "service_pages": {"ultimate": {"description": "Keep me", "available_games": []}},
        }
        new_up = build_upcoming_feed(snapshot, old)
        candidate = build_catalog(snapshot, old, new_up)
        self.assertEqual(set(candidate), {
            "source", "source_pages", "updated_at", "service_counts", "genre_counts",
            "service_pages", "game_count_unique", "games", "addition_date_coverage"
        })
        self.assertEqual(candidate["service_counts"], counts)
        self.assertTrue(candidate["games"][0]["pc_game_pass"])
        self.assertTrue(candidate["games"][0]["essential"])
        self.assertEqual(candidate["service_pages"]["ultimate"]["description"], "Official Xbox Game Pass Ultimate game catalogue from Microsoft.")
        self.assertEqual(candidate["games"][0]["url"].split("/")[2], "www.xbox.com")
        self.assertEqual(candidate["games"][0]["description"], "Microsoft verified product description")
        self.assertEqual(candidate["games"][0]["cover_url"], "https://images.example/poster.jpg")
        self.assertEqual(candidate["games"][0]["hero_url"], "https://images.example/hero.jpg")
        self.assertEqual(candidate["games"][0]["titled_hero_url"], "https://images.example/titled.jpg")
        self.assertEqual(candidate["games"][0]["screenshot_urls"], ["https://images.example/screenshot.jpg"])
        self.assertEqual(candidate["games"][0]["trailer_urls"], ["https://video.example/trailer.mp4"])
        self.assertEqual(candidate["games"][0]["trailers"], snapshot["products"]["PID1"]["Trailers"])
        self.assertEqual(candidate["games"][0]["approximate_size_in_bytes"], 123456789)
        self.assertEqual(candidate["games"][0]["content_rating"], {"RatingSystem": "PEGI", "RatingValue": "18"})
        self.assertEqual(candidate["games"][0]["content_rating_system"], "PEGI")
        self.assertEqual(candidate["games"][0]["content_rating_value"], "18")
        self.assertEqual(candidate["games"][0]["plan_added_dates"], {})
        self.assertNotIn("gamescriptions.com", candidate["games"][0]["url"])
        self.assertEqual(new_up["source"], "Microsoft Xbox Game Pass public catalog")
        self.assertEqual(build_added_dates_index(candidate)["games"], {})


if __name__ == "__main__":
    unittest.main()
