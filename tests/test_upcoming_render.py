import json
import unittest

from bs4 import BeautifulSoup

from catalogue_helpers import render_upcoming_html


class UpcomingRenderContractTests(unittest.TestCase):
    def test_card_count_search_and_multiword_genre_filter_contract(self):
        feed = {
            "updated_at": "2026-12-24T00:00:00+00:00",
            "count": 2,
            "games": [
                {
                    "name": "Turn-Based Example",
                    "description": "A strategy game.",
                    "availability_date": "Jan 28, 2027",
                    "availability_date_type": "arrives",
                    "release_date": "March 7th, 2025",
                    "genres": ["Turn-Based Strategy", "Role-Playing"],
                    "platforms": ["PC (Microsoft Windows)"],
                    "cover_url": "https://example.test/cover.jpg",
                    "screenshot_urls": ["https://example.test/screenshot.jpg"],
                },
                {
                    "name": "Action Example",
                    "description": "An action game.",
                    "availability_date": "TBD",
                    "availability_date_type": "tbd",
                    "genres": ["Action", "Adventure"],
                    "platforms": ["Xbox Series X|S"],
                },
            ],
        }
        html = render_upcoming_html(feed)
        soup = BeautifulSoup(html, "html.parser")
        cards = soup.select("article.game-card")
        self.assertEqual(len(cards), 2)
        self.assertEqual(len(soup.select("#games article.game-card")), feed["count"])
        self.assertIsNotNone(soup.select_one("#search"))
        self.assertIsNotNone(soup.select_one("#genre"))
        self.assertIsNotNone(soup.select_one("#platform"))
        self.assertIsNotNone(soup.select_one("#sort"))
        self.assertIn("turn-based strategy", {
            option.get("value") for option in soup.select("#genre option")
        })
        self.assertIn("pc (microsoft windows)", {
            option.get("value") for option in soup.select("#platform option")
        })
        self.assertIn("expected arrival (soonest)", " ".join(
            option.get_text(" ", strip=True).casefold() for option in soup.select("#sort option")
        ))
        self.assertEqual(cards[0].get("data-arrival-sort"), "2027-01-28")
        self.assertEqual(cards[0].get("data-release-sort"), "2025-03-07")

        genres_by_card = [
            json.loads(card.get("data-genres", "[]"))
            for card in cards
        ]
        self.assertEqual(genres_by_card[0], ["turn-based strategy", "role-playing"])
        self.assertIn("turn-based strategy", genres_by_card[0])
        self.assertIn("JSON.parse(c.dataset.genres||", html)
        self.assertIn("genres.includes(genre)", html)
        self.assertIn("platforms.includes(platform)", html)
        self.assertIn("data-platforms=", html)
        self.assertIn("sortCards()", html)
        self.assertIn("arrival-asc", html)
        self.assertIn('"numberOfItems": 2', html)

    def test_missing_optional_media_does_not_break_cards(self):
        html = render_upcoming_html({
            "updated_at": "2026-12-24T00:00:00+00:00",
            "count": 1,
            "games": [{"name": "No Media Game", "genres": ["Puzzle"]}],
        })
        soup = BeautifulSoup(html, "html.parser")
        card = soup.select_one("article.game-card")
        self.assertIsNotNone(card)
        self.assertIn("No Media Game", card.get_text(" ", strip=True))
        self.assertIsNone(card.select_one("img.cover"))


if __name__ == "__main__":
    unittest.main()
