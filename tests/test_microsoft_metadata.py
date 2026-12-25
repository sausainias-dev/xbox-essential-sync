import unittest

from local_catalogue import _merge_game_data
from microsoft_catalog import MicrosoftCatalog
from microsoft_compat import _microsoft_item


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.status_code = 200
        self.headers = {}

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class MicrosoftMetadataPipelineTests(unittest.TestCase):
    def test_converter_maps_microsoft_media_size_and_original_content_rating(self):
        source_game = {
            "product_id": "PID-1",
            "name": "Example Game",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
        }
        original_rating = {
            "RatingSystem": "ESRB",
            "RatingValue": "Teen",
            "RatingDescriptors": ["Violence"],
        }
        product = {
            "ProductDescriptionShort": "Fresh Microsoft description.",
            "OriginalReleaseDate": "2025-03-04T00:00:00Z",
            "DeveloperName": "Microsoft Developer",
            "PublisherName": "Microsoft Publisher",
            "Image_Poster": {"URL": "https://images.example.test/poster.jpg"},
            "Image_Tile": {"URL": "https://images.example.test/tile.jpg"},
            "Image_Hero": {"URL": "https://images.example.test/hero.jpg"},
            "Image_TitledHero": {"URL": "https://images.example.test/titled-hero.jpg"},
            "Screenshots": [
                {"URL": "https://images.example.test/shot-1.jpg"},
                {"URI": "//images.example.test/shot-2.jpg"},
            ],
            "Videos": [
                {
                    "Uri": "https://video.example.test/trailer-1.mp4",
                    "VideoPurpose": "trailer",
                    "Caption": "Main trailer",
                    "Width": 1920,
                    "Height": 1080,
                },
                {
                    "Uri": "http://xbox-mbr.xboxlive.com/video/trailer-2.mp4",
                    "VideoPurpose": "trailer",
                    "Caption": "Launch trailer",
                },
                {
                    "Uri": "https://video.example.test/preview.mp4",
                    "VideoPurpose": "preview",
                },
            ],
            "ApproximateSizeInBytes": "123456789",
            "ContentRating": original_rating,
            "LocalizedCategories": ["Action", "Adventure"],
            "AvailablePlatforms": ["XboxSeriesX", "PC"],
        }

        row = _microsoft_item(source_game, product, None, "en-US")

        self.assertEqual(row["description"], "Fresh Microsoft description.")
        self.assertEqual(row["poster_url"], "https://images.example.test/poster.jpg")
        self.assertEqual(row["tile_url"], "https://images.example.test/tile.jpg")
        self.assertEqual(row["cover_url"], row["poster_url"])
        self.assertEqual(row["hero_url"], "https://images.example.test/hero.jpg")
        self.assertEqual(row["titled_hero_url"], "https://images.example.test/titled-hero.jpg")
        self.assertEqual(row["screenshot_urls"], [
            "https://images.example.test/shot-1.jpg",
            "https://images.example.test/shot-2.jpg",
        ])
        self.assertEqual(row["trailer_urls"], [
            "https://video.example.test/trailer-1.mp4",
            "https://xbox-mbr.xboxlive.com/video/trailer-2.mp4",
        ])
        self.assertEqual(
            [item["Caption"] for item in row["trailer_metadata"]],
            ["Main trailer", "Launch trailer"],
        )
        self.assertEqual(row["size_bytes"], 123456789)
        self.assertEqual(row["content_rating"], original_rating)
        self.assertEqual(row["content_rating_system"], "ESRB")
        self.assertEqual(row["content_rating_value"], "Teen")

    def test_microsoft_empty_values_clear_stale_facts_but_keep_local_fields(self):
        old = {
            "description": "Stale description",
            "cover_url": "https://old.example.test/cover.jpg",
            "screenshot_urls": ["https://old.example.test/shot.jpg"],
            "hero_url": "https://old.example.test/hero.jpg",
            "trailer_urls": ["https://old.example.test/trailer.mp4"],
            "size_bytes": 987654321,
            "content_rating": {"RatingSystem": "PEGI", "RatingValue": "18"},
            "developer": "Old developer",
            "genres": ["Old genre"],
            "platforms": ["Old platform"],
            "localized_descriptions": {"lt": "Vietinis vertimas"},
            "main_story_hours": 20,
            "game_modes": ["Co-Op"],
            "local_notes": "Keep this note",
        }
        fresh = {
            "product_id": "PID-1",
            "name": "Example Game",
            "description": None,
            "cover_url": None,
            "poster_url": None,
            "tile_url": None,
            "screenshot_urls": [],
            "hero_url": None,
            "titled_hero_url": None,
            "trailer_urls": [],
            "size_bytes": None,
            "content_rating": None,
            "content_rating_system": None,
            "content_rating_value": None,
            "developer": None,
            "publisher": None,
            "genres": [],
            "platforms": [],
        }

        merged = _merge_game_data(old, fresh)

        for field in (
            "description", "cover_url", "screenshot_urls", "hero_url",
            "trailer_urls", "size_bytes", "content_rating", "developer",
        ):
            self.assertEqual(merged[field], fresh[field], field)
        self.assertEqual(merged["genres"], [])
        self.assertEqual(merged["platforms"], [])
        self.assertEqual(merged["localized_descriptions"], {"lt": "Vietinis vertimas"})
        self.assertEqual(merged["main_story_hours"], 20)
        self.assertEqual(merged["game_modes"], ["Co-Op"])
        self.assertEqual(merged["local_notes"], "Keep this note")

    def test_both_hydrations_contribute_unique_screenshots_and_trailers(self):
        client = MicrosoftCatalog("US", "en-US")
        client._get_products_hydration = lambda ids, hydration: (
            {
                "PID-1": {
                    "ProductTitle": "Example Game",
                    "Screenshots": [{"URL": "https://images.example.test/remote.jpg"}],
                }
            }
            if hydration == "RemoteHighSapphire0"
            else {
                "PID-1": {
                    "ProductType": "Game",
                    "Image_Hero": {"URL": "https://images.example.test/mobile-hero.jpg"},
                    "Screenshots": [
                        {"URL": "https://images.example.test/remote.jpg"},
                        {"URL": "https://images.example.test/mobile.jpg"},
                    ],
                }
            }
        )
        client._get_display_catalog_videos = lambda ids: {
            "PID-1": [{
                "Uri": "https://video.example.test/display-catalog.mp4",
                "VideoPurpose": "trailer",
            }]
        }

        product = client.get_products(["PID-1"])["PID-1"]

        self.assertEqual(len(product["Screenshots"]), 2)
        self.assertEqual(len(product["Videos"]), 1)
        self.assertEqual(
            product["Videos"][0]["Uri"],
            "https://video.example.test/display-catalog.mp4",
        )
        self.assertEqual(product["ProductType"], "Game")
        self.assertEqual(
            product["Image_Hero"]["URL"],
            "https://images.example.test/mobile-hero.jpg",
        )


if __name__ == "__main__":
    unittest.main()
