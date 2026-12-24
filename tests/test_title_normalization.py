import unittest

import catalogue_helpers as helpers
from microsoft_catalog import _normalised_title


class TitleNormalizationTests(unittest.TestCase):
    def test_trademark_symbols_are_removed_before_unicode_decomposition(self):
        self.assertEqual(
            helpers.normalize_history_title("Spyro: A Realm Beyond™"),
            sync.normalize_history_title("Spyro: A Realm Beyond"),
        )
        self.assertEqual(
            _normalised_title("Spyro: A Realm Beyond™"),
            _normalised_title("Spyro: A Realm Beyond"),
        )

    def test_registered_trademark_and_copyright_symbols_do_not_change_title_key(self):
        self.assertEqual(
            sync.normalize_history_title("Assassin’s Creed® Mirage"),
            sync.normalize_history_title("Assassin's Creed Mirage"),
        )
        self.assertEqual(
            _normalised_title("Battlefield™ 2042"),
            _normalised_title("Battlefield 2042"),
        )

    def test_ampersand_and_diacritics_are_normalized(self):
        self.assertEqual(
            sync.normalize_history_title("Conker: Live & Reloaded"),
            sync.normalize_history_title("Conker: Live and Reloaded"),
        )
        self.assertEqual(
            sync.normalize_history_title("Piñata"),
            sync.normalize_history_title("Pinata"),
        )


if __name__ == "__main__":
    unittest.main()
