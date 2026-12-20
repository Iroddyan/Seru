"""The same unwatched-file rule serves the Favorites page and Home."""
import unittest
from unittest.mock import Mock

from seru.presentation.waiting import home_favorites_with_waiting, waiting_for_files


def file_row(*, unwatched=True, episode_id=None, movie_id=None, number=None):
    return dict(unwatched=unwatched, relative_path="Title/Season 01/file.mkv",
                episode_id=episode_id, season_number=1 if episode_id else None,
                episode_number=number, episode_end_number=None, movie_id=movie_id)


class WaitingTests(unittest.TestCase):
    def test_home_requests_the_first_eight_files_in_one_batch(self):
        repo = Mock()
        repo.home_personal_favorites.return_value = [{'anime_id': i} for i in range(10)]
        repo.card_files.return_value = {0: [file_row(episode_id=1, number=1)]}
        cards, waiting = home_favorites_with_waiting(repo)
        self.assertEqual(len(cards), 8)
        repo.card_files.assert_called_once_with(list(range(8)))
        self.assertEqual(waiting[0]['badge'], 'New episodes')

    def test_empty_and_watched_only_have_no_badge(self):
        self.assertIsNone(waiting_for_files([]))
        self.assertIsNone(waiting_for_files([file_row(unwatched=False, episode_id=1, number=1)]))

    def test_episode_badge_uses_unwatched_files(self):
        rows = [file_row(unwatched=False, episode_id=1, number=1),
                file_row(episode_id=2, number=2)]
        self.assertEqual(waiting_for_files(rows), {"badge": "New episodes", "line": "S1 · Episode 2"})

    def test_movie_badge_counts_distinct_movies(self):
        movie = file_row(movie_id=1)
        self.assertEqual(waiting_for_files([movie, movie])["badge"], "New movie")
        self.assertEqual(waiting_for_files([movie, file_row(movie_id=2)])["badge"], "New movies")
        self.assertEqual(waiting_for_files([movie, file_row(unwatched=False, movie_id=2)])["badge"],
                         "New movie")
