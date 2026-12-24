import unittest
from unittest.mock import Mock
from microsoft_catalog import BATCH_SIZE, LISTS, MicrosoftCatalog, MicrosoftCatalogError, PASS_IDS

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
        ids = self.client.get_list(LISTS["ultimate"]["pc"]["catalog"], "pc", "ultimate")
        self.assertEqual(ids, ["A", "B"])
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["platformContext"], "pc")
        self.assertEqual(params["subscriptionContext"], PASS_IDS["ultimate"].lower())

    def test_list_rejects_empty_or_wrong_shape(self):
        for payload in ([{"title": "metadata only"}], {"ids": ["A"]}):
            self.session.get.return_value = FakeResponse(payload)
            with self.assertRaises(MicrosoftCatalogError):
                self.client.get_list("sigl", "console", "ultimate")

    def test_products_are_batched_and_complete(self):
        ids = [f"ID{i}" for i in range(BATCH_SIZE + 1)]
        def answer(*args, **kwargs):
            return FakeResponse({"Products": {
                pid: {"ProductTitle": pid} for pid in kwargs["json"]["Products"]
            }})
        self.session.post.side_effect = answer
        result = self.client.get_products(ids)
        self.assertEqual(set(result), set(ids))
        self.assertEqual(self.session.post.call_count, 2)

    def test_missing_product_metadata_fails_closed(self):
        self.session.post.return_value = FakeResponse({"Products": {"A": {"ProductTitle": "A"}}})
        with self.assertRaisesRegex(MicrosoftCatalogError, "omitted 1 of 2"):
            self.client.get_products(["A", "B"])

    def test_plan_mappings_cover_six_existing_services(self):
        self.assertEqual(set(LISTS), {"ultimate", "pc", "premium", "essential"})
        self.assertIn("ea_play", LISTS["ultimate"])
        self.assertIn("ubisoft_classics", LISTS["ultimate"])
        self.assertEqual(LISTS["pc"]["pc"]["catalog"], "609d944c-d395-4c0a-9ea4-e9f39b52c1ad")
        self.assertEqual(LISTS["essential"]["console"]["catalog"], "34031711-5a70-4196-bab7-45757dc2294e")

if __name__ == "__main__":
    unittest.main()
