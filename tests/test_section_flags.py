import unittest

import catalogue_helpers as helpers


class CatalogueFlagNormalizationTests(unittest.TestCase):
    def test_normalise_keeps_order_only_for_flagged_plans(self):
        game = {
            "name": "Example",
            "plans": ["ultimate", "pc"],
            "new_plans": ["ultimate"],
            "leaving_plans": ["pc"],
            "new_plan_order": {"ultimate": 0, "pc": 4},
            "leaving_plan_order": {"pc": 2, "ultimate": 1},
        }
        normalized = helpers.normalise(game)
        self.assertEqual(normalized["new_plan_order"], {"ultimate": 0})
        self.assertEqual(normalized["leaving_plan_order"], {"pc": 2})
        self.assertTrue(normalized["new"])
        self.assertTrue(normalized["leaving"])
        self.assertTrue(normalized["pc_game_pass"])
        self.assertTrue(normalized["ultimate"])

    def test_normalise_does_not_create_leaving_flags(self):
        game = {
            "name": "Not Leaving",
            "plans": ["ultimate"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {"ultimate": 3},
            "leaving_plan_order": {"ultimate": 1},
        }
        normalized = helpers.normalise(game)
        self.assertFalse(normalized["leaving"])
        self.assertEqual(normalized["leaving_plan_order"], {})
        self.assertEqual(normalized["new_plan_order"], {})


if __name__ == "__main__":
    unittest.main()
