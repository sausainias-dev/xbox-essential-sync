import unittest

from microsoft_compat import (
    _display_date, _platforms, build_added_dates_index, build_catalog, build_upcoming_feed, compare_catalogs,
)


class MicrosoftCompatTests(unittest.TestCase):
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
            "products": {"PID1": {"ProductTitle": "Test Game", "AvailablePlatforms": ["PC"], "OriginalReleaseDate": "2025-01-02T00:00:00Z"}},
            "games": [{"product_id": "PID1", "name": "Test Game", "plans": ["essential", "pc", "premium", "ultimate"], "new_plans": [], "leaving_plans": [], "new_plan_order": {}, "leaving_plan_order": {}}],
            "upcoming_games": [],
        }
        old = {
            "source": "Previous published catalogue", "updated_at": "2026-12-22",
            "service_counts": counts,
            "games": [{
                "name": "Test Game", "url": "https://gamescriptions.com/game/123",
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
        self.assertEqual(candidate["service_pages"]["ultimate"]["description"], "Keep me")
        self.assertEqual(candidate["games"][0]["url"].split("/")[2], "www.xbox.com")
        self.assertEqual(candidate["games"][0]["description"], "Previously curated description")
        self.assertEqual(candidate["games"][0]["plan_added_dates"], {})
        self.assertNotIn("gamescriptions.com", candidate["games"][0]["url"])
        self.assertEqual(new_up["source"], "Microsoft Xbox Game Pass public catalog")
        self.assertEqual(build_added_dates_index(candidate)["games"], {})

    def test_diff_report_keeps_plan_mismatches_visible(self):
        old = {"source": "old", "updated_at": "old", "service_counts": {}, "games": [{"name": "A", "plans": ["ultimate"]}]}
        new = {"source": "new", "updated_at": "new", "service_counts": {}, "games": [{"name": "A", "plans": ["pc"]}, {"name": "B", "plans": []}]}
        report = compare_catalogs(old, new, {"count": 0, "games": []}, {"count": 1, "games": [{"name": "B"}]})
        self.assertEqual(report["unique_title_match_count"], 1)
        self.assertEqual(report["plan_membership_mismatch_counts"], {"pc": 1, "ultimate": 1})
        self.assertFalse(report["safe_to_switch_automatically"])


if __name__ == "__main__":
    unittest.main()
