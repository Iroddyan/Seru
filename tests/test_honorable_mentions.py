"""Honorable Mentions filtering never changes rank data."""
import unittest

from seru.presentation.cards import ReleaseYear
from seru.presentation.favorites_filter import filter_honorable_mentions


class HonorableMentionsTests(unittest.TestCase):
    def setUp(self):
        self.cards = [
            {"title": "Zulu", "title_key": "zulu", "release_year": ReleaseYear(), "latest_added": None},
            {"title": "Alpha", "title_key": "alpha", "release_year": ReleaseYear(2000, "index"), "latest_added": "2024-01-01"},
            {"title": "Beta", "title_key": "beta", "release_year": ReleaseYear(2010, "index"), "latest_added": "2025-01-01"},
        ]

    def test_search_and_order(self):
        self.assertEqual([c["title"] for c in filter_honorable_mentions(self.cards, " A ")], ["Alpha", "Beta"])
        self.assertEqual([c["title"] for c in filter_honorable_mentions(self.cards, sort="year")], ["Beta", "Alpha", "Zulu"])
        self.assertEqual([c["title"] for c in filter_honorable_mentions(self.cards, sort="recent")], ["Beta", "Alpha", "Zulu"])
        self.assertEqual(self.cards[0]["title"], "Zulu")

    def test_invalid_sort(self):
        with self.assertRaises(ValueError):
            filter_honorable_mentions(self.cards, sort="unknown")
