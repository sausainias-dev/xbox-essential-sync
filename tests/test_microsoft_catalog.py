import unittest
from unittest.mock import Mock, patch

from microsoft_catalog import BATCH_SIZE, PLAN_LISTS, SIDE_LISTS, MicrosoftCatalog, MicrosoftCatalogError, PASS_IDS, PASS_UBISOFT_PC, active_game_pass_durable_products, canonicalize_products, derive_pass_memberships, filter_game_products


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload, self.status_code = payload, status_code
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")
    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class MicrosoftCatalogTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.client = MicrosoftCatalog("US", "en-US", self.session)

    def test_list_request_uses_plan_and_platform_context(self):
        self.session.get.return_value = FakeResponse([{"title": "List"}, {"id": "A"}, {"id": "B"}, {"id": "A"}])
        ids = self.client.get_list(PLAN_LISTS["ultimate"]["pc"]["catalog"][0], "pc", "ultimate")
        self.assertEqual(ids, ["A", "B"])
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["platformContext"], "pc")
        self.assertEqual(params["subscriptionContext"], PASS_IDS["ultimate"].lower())

    def test_optional_lists_may_be_empty_but_catalogs_may_not(self):
        self.session.get.return_value = FakeResponse([])
        self.assertEqual(self.client.get_list("sigl", "console", "ultimate", allow_empty=True), [])
        with self.assertRaises(MicrosoftCatalogError):
            self.client.get_list("sigl", "console", "ultimate")

    def test_list_rejects_non_array(self):
        self.session.get.return_value = FakeResponse({"ids": ["A"]})
        with self.assertRaises(MicrosoftCatalogError):
            self.client.get_list("sigl", "console", "ultimate")

    def test_products_fetch_both_hydrations_in_bounded_batches(self):
        ids = [f"ID{i}" for i in range(BATCH_SIZE + 1)]
        def answer(*args, **kwargs):
            payload = {}
            for pid in kwargs["json"]["Products"]:
                payload[pid] = {"ProductTitle": pid}
                if kwargs["params"]["hydration"] == "MobileDetailsForConsole":
                    payload[pid].update({"ProductType": "Game", "IsEAPlay": False})
            return FakeResponse({"Products": payload})
        self.session.post.side_effect = answer
        self.session.get.side_effect = lambda *args, **kwargs: FakeResponse({
            "Products": [
                {
                    "ProductId": product_id,
                    "LocalizedProperties": [{"Videos": [{
                        "Uri": f"https://video.example.test/{product_id}.mp4",
                        "VideoPurpose": "trailer",
                    }]}],
                }
                for product_id in kwargs["params"]["bigIds"].split(",")
            ]
        })
        result = self.client.get_products(ids)
        self.assertEqual(set(result), set(ids))
        self.assertEqual(self.session.post.call_count, 4)
        self.assertEqual(result["ID0"]["ProductType"], "Game")
        hydratations = [call.kwargs["params"]["hydration"] for call in self.session.post.call_args_list]
        self.assertEqual(hydratations.count("RemoteHighSapphire0"), 2)
        self.assertEqual(hydratations.count("MobileDetailsForConsole"), 2)

    @patch("microsoft_catalog.time.sleep")
    def test_transient_504_retries_and_returns_complete_response(self, sleep):
        self.session.post.side_effect = [
            FakeResponse({"Products": {}}, status_code=504),
            FakeResponse({"Products": {"A": {"ProductTitle": "A"}}}),
            FakeResponse({"Products": {"A": {"ProductType": "Game"}}}),
        ]
        self.session.get.return_value = FakeResponse({"Products": []})
        result = self.client.get_products(["A"])
        self.assertEqual(result["A"]["ProductTitle"], "A")
        self.assertEqual(result["A"]["ProductType"], "Game")
        self.assertEqual(self.session.post.call_count, 3)
        sleep.assert_called_once()

    @patch("microsoft_catalog.time.sleep")
    def test_retry_after_rate_limit_then_fail_closed_after_attempt_limit(self, sleep):
        self.session.get.side_effect = [
            FakeResponse({}, status_code=503),
            FakeResponse({}, status_code=504),
            FakeResponse({}, status_code=504),
        ]
        with self.assertRaises(RuntimeError):
            self.client.get_list("sigl", "console", "ultimate")
        self.assertEqual(self.session.get.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_missing_product_metadata_fails_closed(self):
        self.session.post.return_value = FakeResponse({"Products": {"A": {"ProductTitle": "A"}}})
        with self.assertRaisesRegex(MicrosoftCatalogError, "omitted 1 of 2"):
            self.client.get_products(["A", "B"])


    def test_canonicalize_groups_same_xbox_title_id_across_platform_skus(self):
        products = {
            "CONSOLE": {
                "ProductTitle": "Game Alpha", "XboxTitleId": "123",
                "AvailablePlatforms": ["XboxSeriesX"],
                "PassMetadataByPassProductId": {"PASS": {"EntryDateUTC": "2024-01-01T00:00:00Z"}},
            },
            "PC": {
                "ProductTitle": "Game Alpha for PC", "XboxTitleId": "123",
                "AvailablePlatforms": ["PC"],
                "PassMetadataByPassProductId": {"PASS": {"EntryDateUTC": "2024-02-01T00:00:00Z"}},
            },
            "BETA_XBOX": {
                "ProductTitle": "Game Beta", "XboxTitleId": "456",
                "AvailablePlatforms": ["XboxSeriesX"],
            },
            "BETA_PC": {
                "ProductTitle": "Game Beta", "XboxTitleId": "789",
                "AvailablePlatforms": ["PC"],
            },
            "SAME_PLATFORM_1": {
                "ProductTitle": "Game Gamma", "XboxTitleId": "111",
                "AvailablePlatforms": ["XboxSeriesX"],
            },
            "SAME_PLATFORM_2": {
                "ProductTitle": "Game Gamma", "XboxTitleId": "222",
                "AvailablePlatforms": ["XboxSeriesX"],
            },
            "BASE": {
                "ProductTitle": "Game Delta", "XCloudTitleId": "SHARED",
                "AvailablePlatforms": ["XboxSeriesX"],
            },
            "ADDON": {
                "ProductTitle": "Game Delta Expansion", "XCloudTitleId": "SHARED",
                "AvailablePlatforms": ["XboxSeriesX"],
            },
        }
        merged, mapping, groups = canonicalize_products(products)
        self.assertEqual(mapping["CONSOLE"], mapping["PC"])
        self.assertEqual(mapping["BETA_XBOX"], mapping["BETA_PC"])
        self.assertNotEqual(mapping["SAME_PLATFORM_1"], mapping["SAME_PLATFORM_2"])
        self.assertNotEqual(mapping["BASE"], mapping["ADDON"])
        self.assertEqual(len(merged), 6)
        combined = merged[mapping["CONSOLE"]]
        self.assertEqual(set(combined["AvailablePlatforms"]), {"XboxSeriesX", "PC"})
        self.assertEqual(
            combined["PassMetadataByPassProductId"]["PASS"]["EntryDateUTC"],
            "2024-01-01T00:00:00Z",
        )
        self.assertEqual(set(combined["SourceProductIds"]), {"CONSOLE", "PC"})


    def test_display_catalog_reads_videos_from_localized_product_details(self):
        self.session.get.return_value = FakeResponse({"Products": [{
            "ProductId": "GAME",
            "LocalizedProperties": [{
                "Language": "en-US",
                "Videos": [{
                    "Uri": "http://xbox-mbr.xboxlive.com/video/trailer/manifest",
                    "VideoPurpose": "trailer",
                    "Caption": "Official trailer",
                }],
            }],
        }]})

        result = self.client._get_display_catalog_videos(["GAME"])

        self.assertEqual(result["GAME"][0]["Caption"], "Official trailer")
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["bigIds"], "GAME")
        self.assertEqual(params["fieldsTemplate"], "Details")
        self.assertEqual(params["languages"], "en-US")

    def test_mobile_hydration_adds_product_type_and_platform_fallback(self):
        ids = ["GAME", "DLC"]
        def answer(*args, **kwargs):
            hydration = kwargs["params"]["hydration"]
            if hydration == "RemoteHighSapphire0":
                return FakeResponse({"Products": {
                    "GAME": {"ProductTitle": "Game", "PassMetadataByPassProductId": {}, "AvailablePlatforms": []},
                    "DLC": {"ProductTitle": "Game Add-on", "AvailablePlatforms": []},
                }})
            return FakeResponse({"Products": {
                "GAME": {
                    "ProductType": "Game", "AllowedPlatforms": ["Windows.Xbox", "Windows.Desktop"],
                    "XboxConsoleGenCompatible": ["ConsoleGen9", "ConsoleGen8"],
                    "XboxTitleId": "123", "IsEAPlay": True,
                },
                "DLC": {"ProductType": "Durable", "AllowedPlatforms": ["Windows.Desktop"]},
            }})
        self.session.post.side_effect = answer
        self.session.get.return_value = FakeResponse({"Products": []})
        products = self.client.get_products(ids)
        self.assertEqual(products["GAME"]["ProductType"], "Game")
        self.assertEqual(products["GAME"]["IsEAPlay"], True)
        self.assertEqual(set(products["GAME"]["AvailablePlatforms"]), {"XboxSeriesX", "XboxOne", "PC"})
        self.assertEqual(products["DLC"]["ProductType"], "Durable")
        self.assertEqual(products["DLC"]["AvailablePlatforms"], ["PC"])

    def test_only_durable_products_in_current_game_pass_plans_enter_dlc_candidates(self):
        raw_products = {
            "DLC-ULT": {"ProductTitle": "Ultimate DLC", "ProductType": "Durable"},
            "DLC-PC": {"ProductTitle": "PC DLC", "ProductType": "Durable"},
            "DLC-EA": {"ProductTitle": "EA Play Extra", "ProductType": "Durable"},
            "DLC-COMING": {"ProductTitle": "Coming Soon DLC", "ProductType": "Durable"},
            "GAME": {"ProductTitle": "Base Game", "ProductType": "Game"},
        }
        membership = {
            "DLC-ULT": ["ultimate"],
            "DLC-PC": ["pc", "ultimate"],
            "DLC-EA": ["ea_play"],
        }

        result = active_game_pass_durable_products(raw_products, membership)

        self.assertEqual(
            [item["product_id"] for item in result],
            ["DLC-PC", "DLC-ULT"],
        )
        self.assertEqual(result[0]["plans"], ["pc", "ultimate"])
        self.assertEqual(result[1]["plans"], ["ultimate"])

    def test_known_non_game_products_are_excluded_from_game_catalog(self):
        from microsoft_catalog import _merge_products
        merged_id, merged = _merge_products([
            ("DLC", {"ProductTitle": "Game Add-on", "ProductType": "Durable", "AvailablePlatforms": ["PC"]})
        ])
        self.assertEqual(merged["ProductType"], "Durable")
        self.assertEqual(merged_id, "DLC")

    def test_filter_known_non_games_and_retain_unknown_product_types(self):
        products = {
            "GAME": {"ProductTitle": "Game", "ProductType": "Game"},
            "DLC": {"ProductTitle": "Game Add-on", "ProductType": "Durable"},
            "UNKNOWN": {"ProductTitle": "Unknown Type"},
            "APPLICATION": {"ProductTitle": "App", "ProductType": "Application"},
        }
        included, excluded = filter_game_products(products)
        self.assertEqual(set(included), {"GAME", "UNKNOWN"})
        self.assertEqual(excluded, {"DLC": "Durable", "APPLICATION": "Application"})

    def test_pass_metadata_derives_plan_membership_and_respects_pc_platform(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        product = {
            "AvailablePlatforms": ["PC", "XboxSeriesX"],
            "IsEAPlay": False,
            "PassMetadataByPassProductId": {
                PASS_IDS["pc"]: {
                    "EntryDateUTC": "2025-01-01T00:00:00Z",
                    "ExitDateUTC": "2027-01-01T00:00:00Z",
                },
                PASS_IDS["premium"]: {"EntryDateUTC": "2025-02-01T00:00:00Z"},
                PASS_IDS["ultimate"]: {"EntryDateUTC": "2025-03-01T00:00:00Z"},
                PASS_IDS["essential"]: {"EntryDateUTC": "2025-04-01T00:00:00Z"},
                PASS_IDS["ea_play"]: {"EntryDateUTC": "2025-05-01T00:00:00Z"},
                PASS_IDS["ubisoft_classics"]: {"EntryDateUTC": "2025-06-01T00:00:00Z"},
            },
        }
        membership = derive_pass_memberships(product, now)
        self.assertEqual(set(membership["plans"]), {"pc", "premium", "essential"})
        self.assertTrue(membership["ea_play"])
        self.assertTrue(membership["ubisoft_classics"])

        console_only = dict(product)
        console_only["AvailablePlatforms"] = ["XboxSeriesX"]
        self.assertNotIn("pc", derive_pass_memberships(console_only, now)["plans"])

    def test_pass_membership_handles_future_tba_and_expired_entries(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        future = {
            "AvailablePlatforms": ["PC"],
            "PassMetadataByPassProductId": {
                PASS_IDS["ultimate"]: {"EntryDateUTC": "9999-12-30T00:00:00Z"},
                PASS_IDS["pc"]: {"EntryDateUTC": "9999-12-30T00:00:00Z"},
            },
        }
        future_membership = derive_pass_memberships(future, now)
        self.assertTrue(future_membership["coming"])
        self.assertIn("pc", future_membership["plans"])

        expired = {
            "AvailablePlatforms": ["PC"],
            "PassMetadataByPassProductId": {
                PASS_IDS["pc"]: {
                    "EntryDateUTC": "2025-01-01T00:00:00Z",
                    "ExitDateUTC": "2026-01-01T00:00:00Z",
                }
            },
        }
        self.assertNotIn("pc", derive_pass_memberships(expired, now)["plans"])

    def test_merge_preserves_a_tba_pass_entry(self):
        from microsoft_catalog import _merge_products
        _, product = _merge_products([
            ("A", {
                "ProductTitle": "Future Game",
                "PassMetadataByPassProductId": {
                    PASS_IDS["pc"]: {"EntryDateUTC": "9999-12-30T00:00:00Z"}
                },
            }),
            ("B", {
                "ProductTitle": "Future Game",
                "PassMetadataByPassProductId": {
                    PASS_IDS["pc"]: {"EntryDateUTC": "9999-12-30T00:00:00Z"}
                },
            }),
        ])
        self.assertEqual(
            product["PassMetadataByPassProductId"][PASS_IDS["pc"]]["EntryDateUTC"],
            "9999-12-30T00:00:00Z",
        )

    def test_plan_mappings_cover_six_services(self):
        self.assertEqual(set(PLAN_LISTS), {"ultimate", "pc", "premium", "essential"})
        self.assertEqual(set(SIDE_LISTS), {"ea_play", "ubisoft_classics"})
        self.assertEqual(set(SIDE_LISTS["ea_play"]), {"ultimate"})
        self.assertEqual(set(SIDE_LISTS["ubisoft_classics"]), {"ultimate"})
        self.assertEqual(SIDE_LISTS["ea_play"]["ultimate"][1:], ("console", "ultimate"))
        self.assertEqual(SIDE_LISTS["ubisoft_classics"]["ultimate"][1:], ("console", "ultimate"))
        self.assertEqual(len(PASS_IDS), 6)


if __name__ == "__main__":
    unittest.main()
