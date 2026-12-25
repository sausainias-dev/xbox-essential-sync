import tempfile
import unittest
from pathlib import Path

from microsoft_dlc import build_gamepass_dlc, referenced_parent_product_ids


class MicrosoftDlcTests(unittest.TestCase):
    def setUp(self):
        self.base_id = "BASE00000001"
        self.dlc_id = "DLC000000001"
        self.products = {
            self.base_id: {
                "ProductType": "Game",
                "ProductTitle": "Base Game",
            },
            self.dlc_id: {
                "ProductType": "Durable",
                "ProductTitle": "Base Game Expansion",
                "ParentProductId": self.base_id,
            },
            "DLC000000002": {
                "ProductType": "Durable",
                "ProductTitle": "Not Included Add-on",
            },
            "APP000000001": {
                "ProductType": "Application",
                "ProductTitle": "Companion App",
            },
        }

    def test_only_durable_products_in_active_game_pass_plan_lists_are_included(self):
        memberships = {
            self.dlc_id: ["ultimate", "pc"],
            "DLC000000002": [],
            "APP000000001": ["ultimate"],
        }
        result = build_gamepass_dlc(self.products, memberships)
        self.assertEqual([row["product_id"] for row in result], [self.dlc_id])
        self.assertEqual(result[0]["plans"], ["pc", "ultimate"])
        self.assertEqual(result[0]["product_type"], "Durable")

    def test_explicit_parent_is_verified_against_hydrated_game_product(self):
        result = build_gamepass_dlc(self.products, {self.dlc_id: ["ultimate"]})
        self.assertEqual(result[0]["base_game_product_id"], self.base_id)
        self.assertEqual(result[0]["microsoft_parent_product_id"], self.base_id)
        self.assertEqual(result[0]["relationship_source"], "ParentProductId")

    def test_relationship_collection_uses_only_explicit_parent_semantics(self):
        self.products[self.dlc_id].pop("ParentProductId")
        self.products[self.dlc_id]["ProductRelationships"] = [{
            "RelationshipType": "RequiresBaseGame",
            "ProductId": self.base_id,
        }]
        result = build_gamepass_dlc(self.products, {self.dlc_id: ["premium"]})
        self.assertEqual(result[0]["base_game_product_id"], self.base_id)
        self.assertEqual(result[0]["relationship_source"], "ProductRelationships")

    def test_unknown_or_non_game_parent_is_not_invented(self):
        self.products[self.dlc_id]["ParentProductId"] = "UNKNOWN00001"
        result = build_gamepass_dlc(self.products, {self.dlc_id: ["ultimate"]})
        self.assertIsNone(result[0]["base_game_product_id"])
        self.assertEqual(result[0]["microsoft_parent_product_id"], "UNKNOWN00001")
        self.assertIsNone(result[0]["relationship_source"])

        self.products["UNKNOWN00001"] = {"ProductType": "Durable", "ProductTitle": "Another Add-on"}
        result = build_gamepass_dlc(self.products, {self.dlc_id: ["ultimate"]})
        self.assertIsNone(result[0]["base_game_product_id"])

    def test_titles_are_never_used_as_parent_relationships(self):
        self.products[self.dlc_id].pop("ParentProductId")
        self.products[self.dlc_id]["ProductTitle"] = "Base Game Expansion"
        result = build_gamepass_dlc(self.products, {self.dlc_id: ["ultimate"]})
        self.assertIsNone(result[0]["base_game_product_id"])
        self.assertIsNone(result[0]["microsoft_parent_product_id"])

    def test_only_core_game_pass_plans_qualify(self):
        memberships = {self.dlc_id: ["ea_play", "ubisoft_classics"]}
        self.assertEqual(build_gamepass_dlc(self.products, memberships), [])

    def test_parent_ids_can_be_hydrated_separately(self):
        self.products[self.dlc_id]["ProductRelationships"] = [{
            "RelationshipType": "Parent",
            "ProductId": self.base_id,
        }]
        self.products[self.dlc_id].pop("ParentProductId")
        self.assertEqual(referenced_parent_product_ids(self.products), [self.base_id])


if __name__ == "__main__":
    unittest.main()
