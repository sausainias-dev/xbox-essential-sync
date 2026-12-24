import unittest
from unittest.mock import Mock

from microsoft_catalog import BATCH_SIZE, PLAN_LISTS, SIDE_LISTS, MicrosoftCatalog, MicrosoftCatalogError, PASS_IDS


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

    def test_products_are_batched_and_complete(self):
        ids = [f"ID{i}" for i in range(BATCH_SIZE + 1)]
        def answer(*args, **kwargs):
            return FakeResponse({"Products": {pid: {"ProductTitle": pid} for pid in kwargs["json"]["Products"]}})
        self.session.post.side_effect = answer
        result = self.client.get_products(ids)
        self.assertEqual(set(result), set(ids))
        self.assertEqual(self.session.post.call_count, 2)

    def test_missing_product_metadata_fails_closed(self):
        self.session.post.return_value = FakeResponse({"Products": {"A": {"ProductTitle": "A"}}})
        with self.assertRaisesRegex(MicrosoftCatalogError, "omitted 1 of 2"):
            self.client.get_products(["A", "B"])

    def test_plan_mappings_cover_six_services(self):
        self.assertEqual(set(PLAN_LISTS), {"ultimate", "pc", "premium", "essential"})
        self.assertEqual(set(SIDE_LISTS), {"ea_play", "ubisoft_classics"})
        self.assertEqual(len(PASS_IDS), 6)


if __name__ == "__main__":
    unittest.main()
