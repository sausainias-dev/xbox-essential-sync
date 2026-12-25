import unittest

from microsoft_compat import (
    _content_rating, _display_date, _index_previous, _match_previous,
    _platforms, _trailers,
    build_added_dates_index, build_catalog, build_upcoming_feed,
)


class MicrosoftCompatTests(unittest.TestCase):
    def test_microsoft_trailer_formaturl_hls_dash_and_preview_image_are_normalized(self):
        product = {
            "Trailers": [
                {
                    "Caption": "33 Immortals - Announcement Trailer",
                    "ClosedCaptionsURL": None,
                    "PreviewImageURL": "https://store-images.s-microsoft.com/image/trailer-preview",
                    "FormatURL": {
                        "Smooth": None,
                        "Dash": "https://cdn.trailers.xboxservices.com/trailers/example/manifest.mpd",
                        "Hls": "https://cdn.trailers.xboxservices.com/trailers/example/manifest.m3u8?packagedStreaming=true",
                    },
                },
                {
                    "Caption": "Second trailer",
                    "PreviewImageURL": "https://store-images.s-microsoft.com/image/second-preview",
                    "FormatURL": {
                        "Smooth": None,
                        "Dash": "https://cdn.trailers.xboxservices.com/trailers/example/second.mpd",
                        "Hls": "https://cdn.trailers.xboxservices.com/trailers/example/second.m3u8",
                    },
                },
            ]
        }
        trailers = _trailers(product)
        self.assertEqual(len(trailers), 2)
        self.assertEqual(trailers[0]["title"], "33 Immortals - Announcement Trailer")
        self.assertEqual(trailers[0]["url"], "https://cdn.trailers.xboxservices.com/trailers/example/manifest.m3u8?packagedStreaming=true")
        self.assertEqual(trailers[0]["type"], "hls")
        self.assertEqual(trailers[0]["dash_url"], "https://cdn.trailers.xboxservices.com/trailers/example/manifest.mpd")
        self.assertEqual(trailers[0]["thumbnail_url"], "https://store-images.s-microsoft.com/image/trailer-preview")
        self.assertEqual(trailers[0]["source"], "Microsoft")

    def test_microsoft_content_rating_long_name_age_and_rating_system_are_normalized(self):
        raw = {
            "LongName": "PEGI 12",
            "Description": "Suitable for ages twelve and up.",
            "Age": 12,
            "LogoUrl": "https://store-images.s-microsoft.com/image/pegi-logo",
            "RatingSystemUrl": "https://www.pegi.info",
            "RatingSystem": "PEGI",
            "LocalizedDescriptors": ["Violence"],
        }
        original, system, value, age = _content_rating({"ContentRating": raw})
        self.assertEqual(original, raw)
        self.assertEqual(system, "PEGI")
        self.assertEqual(value, "12")
        self.assertEqual(age, 12)

    def test_microsoft_content_rating_can_use_long_name_without_embedded_board_prefix(self):
        original, system, value, age = _content_rating({
            "ContentRating": {
                "LongName": "Teen",
                "Age": "13",
                "RatingSystem": "ESRB",
                "LocalizedDescriptors": ["Violence"],
            }
        })
        self.assertEqual(system, "ESRB")
        self.assertEqual(value, "Teen")
        self.assertEqual(age, 13)

    def test_platform_names_match_site_contract(self):
        self.assertEqual(_platforms({"AvailablePlatforms": ["XboxSeriesX", "XboxOne", "PC", "XCloud"]}),
            ["Xbox Series X|S", "Xbox One", "PC (Microsoft Windows)", "Cloud Gaming"])

    def test_related_games_are_attached_only_by_explicit_microsoft_product_ids(self):
        game_rows = [
            {
                "product_id": "GAME000001",
                "name": "Example Game",
                "plans": ["ultimate"],
                "new_plans": [],
                "leaving_plans": [],
                "new_plan_order": {},
                "leaving_plan_order": {},
            },
            {
                "product_id": "GAME000002",
                "name": "Related Game",
                "plans": ["ultimate"],
                "new_plans": [],
                "leaving_plans": [],
                "new_plan_order": {},
                "leaving_plan_order": {},
            },
        ]
        snapshot = {
            "market": "US",
            "language": "en-US",
            "updated_at": "2026-12-25T00:00:00+00:00",
            "service_counts": {
                "essential": 0, "pc": 0, "premium": 0, "ultimate": 2,
                "ea_play": 0, "ubisoft_classics": 0,
            },
            "games": game_rows,
            "gamepass_dlc": [],
            "products": {
                "GAME000001": {
                    "ProductTitle": "Example Game",
                    "ProductType": "Game",
                    "RelatedProducts": [{"ProductId": "GAME000002"}],
                },
                "GAME000002": {
                    "ProductTitle": "Related Game",
                    "ProductType": "Game",
                },
            },
            "product_to_canonical": {"GAME000001": "GAME000001", "GAME000002": "GAME000002"},
        }

        catalog = build_catalog(snapshot, {}, {"games": []})
        game = next(item for item in catalog["games"] if item["product_id"] == "GAME000001")

        self.assertEqual(game["related_games"], [{
            "product_id": "GAME000002",
            "name": "Related Game",
            "url": "https://www.xbox.com/en-US/games/store/related-game/GAME000002",
        }])

    def test_dlc_modal_data_contains_store_link_to_verified_base_game(self):
        counts = {
            "essential": 0, "pc": 0, "premium": 0, "ultimate": 0,
            "ea_play": 0, "ubisoft_classics": 0,
        }
        base_product = {
            "ProductTitle": "Test Game",
            "ProductType": "Game",
            "AvailablePlatforms": ["XboxSeriesX"],
        }
        dlc_product = {
            "ProductTitle": "Test Game Expansion",
            "ProductType": "Durable",
            "AvailablePlatforms": ["XboxSeriesX"],
        }
        snapshot = {
            "market": "US",
            "language": "en-US",
            "updated_at": "2026-12-25T00:00:00+00:00",
            "service_counts": counts,
            "products": {"BASE1": base_product},
            "games": [],
            "gamepass_dlc": [{
                "product_id": "DLC1",
                "name": "Test Game Expansion",
                "plans": ["ultimate"],
                "product_type": "Durable",
                "base_game_product_id": "BASE1",
                "base_game_name": "Test Game",
                "product": dlc_product,
            }],
        }

        catalog = build_catalog(snapshot, {}, {"games": []})
        dlc = catalog["gamepass_dlc"][0]

        self.assertEqual(dlc["base_game_product_id"], "BASE1")
        self.assertEqual(dlc["base_game_name"], "Test Game")
        self.assertEqual(
            dlc["base_game_url"],
            "https://www.xbox.com/en-US/games/store/test-game/BASE1",
        )

    def test_tba_release_dates_are_not_fabricated(self):
        self.assertIsNone(_display_date("9998-12-30T00:00:00Z"))
        self.assertIsNone(_display_date("not-a-date"))
        self.assertEqual(_display_date("2026-12-24T00:00:00Z"), "Dec 24, 2026")

    def test_legacy_reuse_requires_product_id_or_unique_exact_title_year(self):
        same_title = [
            {"product_id": "OLD2024", "name": "Same Game", "year": 2024},
            {"product_id": "OLD2025", "name": "Same Game", "year": 2025},
        ]
        index = _index_previous(same_title)

        self.assertIsNone(
            _match_previous({"name": "Same Game", "year": 2026}, index, set())
        )
        self.assertIsNone(
            _match_previous({"name": "Same Game"}, index, set())
        )
        self.assertIs(
            _match_previous({"name": "Same Game", "year": 2025}, index, set()),
            same_title[1],
        )
        self.assertIs(
            _match_previous({"name": "Renamed Game", "product_id": "OLD2024"}, index, set()),
            same_title[0],
        )

    def test_existing_schema_and_counts_are_preserved(self):
        counts = {"essential": 1, "pc": 1, "premium": 1, "ultimate": 1, "ea_play": 0, "ubisoft_classics": 0}
        snapshot = {
            "market": "US", "language": "en-US", "updated_at": "2026-12-24T00:00:00+00:00",
            "service_counts": counts,
            "products": {"PID1": {"ProductTitle": "Test Game", "ProductDescriptionShort": "Microsoft verified product description", "ProductType": "Game", "AvailablePlatforms": ["PC"], "OriginalReleaseDate": "2025-01-02T00:00:00Z"}},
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
            "service_pages", "game_count_unique", "games", "addition_date_coverage",
            "gamepass_dlc", "gamepass_dlc_count"
        })
        self.assertEqual(candidate["service_counts"], counts)
        self.assertEqual(candidate["gamepass_dlc"], [])
        self.assertEqual(candidate["gamepass_dlc_count"], 0)
        self.assertTrue(candidate["games"][0]["pc_game_pass"])
        self.assertTrue(candidate["games"][0]["essential"])
        self.assertEqual(candidate["service_pages"]["ultimate"]["description"], "Official Xbox Game Pass Ultimate game catalogue from Microsoft.")
        self.assertEqual(candidate["games"][0]["url"].split("/")[2], "www.xbox.com")
        self.assertEqual(candidate["games"][0]["description"], "Microsoft verified product description")
        self.assertEqual(candidate["games"][0]["plan_added_dates"], {})
        self.assertNotIn("gamescriptions.com", candidate["games"][0]["url"])
        self.assertEqual(new_up["source"], "Microsoft Xbox Game Pass public catalog")
        self.assertEqual(build_added_dates_index(candidate)["games"], {})


if __name__ == "__main__":
    unittest.main()
