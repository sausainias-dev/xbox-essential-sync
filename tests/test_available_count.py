import unittest

import sync


class FakeHeading:
    def __init__(self, text):
        self.text = text

    def inner_text(self):
        return self.text


class FakeLocator:
    def __init__(self, items):
        self.items = items

    def count(self):
        return len(self.items)

    def nth(self, index):
        return self.items[index]

    def inner_text(self):
        return self.items[0] if self.items else ""


class FakePage:
    url = "https://gamescriptions.com/subscription/service/xbox_pc"

    def __init__(self, headings=None, body_text="", delayed_heading=None):
        self.headings = list(headings or [])
        self.body_text = body_text
        self.delayed_heading = delayed_heading
        self.wait_calls = 0

    def locator(self, selector):
        if selector == sync.AVAILABLE_HEADING_SELECTOR:
            return FakeLocator(self.headings)
        if selector == "body":
            return FakeLocator([self.body_text])
        raise AssertionError(f"Unexpected selector: {selector}")

    def wait_for_timeout(self, milliseconds):
        self.wait_calls += 1
        if self.delayed_heading is not None and self.wait_calls == 1:
            self.headings.append(FakeHeading(self.delayed_heading))
            self.body_text = self.delayed_heading

    def title(self):
        return "Game Pass for PC - Full Game Catalog"


class AvailableGamesCountTests(unittest.TestCase):
    def test_reads_count_from_any_semantic_heading_level(self):
        page = FakePage(headings=[FakeHeading("New Releases"), FakeHeading("Available Games (606)")])
        self.assertEqual(sync.expected_count(page), 606)
        self.assertIsNotNone(sync.available_heading(page))

    def test_reads_count_from_body_when_heading_semantics_change(self):
        page = FakePage(body_text="Overview\\nAvailable Games \\n ( 109 )\\nSearch")
        self.assertEqual(sync.expected_count(page), 109)

    def test_waits_for_delayed_count_instead_of_failing_early(self):
        page = FakePage(delayed_heading="Available Games (606)")
        self.assertEqual(
            sync.wait_for_available_count(page, "pc", timeout_ms=1000, poll_interval_ms=1),
            606,
        )
        self.assertEqual(page.wait_calls, 1)

    def test_timeout_fails_closed_with_page_diagnostics(self):
        page = FakePage(body_text="The source list is temporarily unavailable.")
        with self.assertRaisesRegex(RuntimeError, "pc: could not read Available Games count after"):
            sync.wait_for_available_count(page, "pc", timeout_ms=2, poll_interval_ms=1)


if __name__ == "__main__":
    unittest.main()
