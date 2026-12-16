"""Focused checks for D1 wording and shared detail behavior."""
import re
import unittest
from pathlib import Path

from seru.library.summary import show_line
from seru.ui.library_detail import same_title


class D1FoundationsTests(unittest.TestCase):
    def test_title_comparison_normalizes_punctuation_and_case(self):
        self.assertTrue(same_title('The Shawshank Redemption', 'the shawshank: redemption'))
        self.assertTrue(same_title('Ludwig', 'Ludwig'))
        self.assertFalse(same_title('Dune', 'Dune Part Two'))
        self.assertFalse(same_title('', ''))

    def test_summary_avoids_duplicate_count_and_preserves_partial_ranges(self):
        def row(n, watched=False):
            return dict(episode_id=n, movie_id=None, unwatched=not watched,
                        season_number=3, episode_number=n, episode_end_number=None,
                        relative_path=f'Show/Season 3/E{n}.mkv')
        rows = [row(n) for n in (1, 2, 3, 5)]
        line = show_line(rows, displayed_count=4)
        self.assertIn('1–3, 5', line)
        self.assertNotIn(' | ', line)
        self.assertNotIn('4 episodes', line)
        other = dict(row(6), season_number=4, relative_path='Show/Season 4/E6.mkv')
        self.assertIn('5 episodes', show_line([*rows, other], displayed_count=6))
        self.assertNotIn('5 episodes', show_line([*rows, other], displayed_count=5))
        self.assertEqual(show_line([row(1)], displayed_count=1), 'S3 · Episode 1')
        self.assertEqual(show_line([row(1), row(2), row(3)], displayed_count=3), 'S3 · Episodes 1–3')
        self.assertEqual(show_line([row(1, watched=True), row(2), row(3), row(5)], displayed_count=4),
                         'S3 · Episodes 2–3, 5')

    def test_css_hex_is_limited_to_tokens_and_pending_chart_palette(self):
        base = Path(__file__).resolve().parents[1] / 'seru' / 'ui'
        offenders = []
        for path in base.glob('*.py'):
            if path.name == 'theme.py':
                continue
            text = path.read_text()
            if path.name == 'home.py':
                # D3 replaces these existing categorical chart colors.
                text = re.sub(r'\.home-seg-[0-5] \{ background-color: #[0-9a-fA-F]{6}; \}', '', text)
            if re.search(r'#[0-9a-fA-F]{6}\b', text):
                offenders.append(path.name)
        self.assertEqual(offenders, [])


if __name__ == '__main__':
    unittest.main()
