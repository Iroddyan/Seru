"""People directory checks using scratch indexes and provider fixtures."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import test_progress as fixtures
from seru.database.people import PAGE_SIZE, PeopleQuery, directory
from seru.metadata.credits import Credit, CreditBatch, normalize_role


def person(pid, name, role="Director", episode=False):
    return Credit(str(pid), name, normalize_role(role), role, episode_only=episode)


class DirectoryTests(TestCase):
    def setUp(self):
        self.f = fixtures.ProgressTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.repo = self.f.repo

    def add(self, title, *people, library="movies", score=None):
        tid, *_ = self.f.index(title, library=library, name=f"{title}.mkv")
        provider = "anilist" if library == "anime" else "tmdb"
        key = title.lower()
        self.repo.set_metadata_match(library, key, provider, str(tid))
        job = self.repo.credit_job(library, key, "movie" if library == "movies" else "series")
        self.repo.save_credits(job, self.repo.claim_credits(job), CreditBatch(people))
        if score is not None:
            payload = {"averageScore": score * 10} if library == "anime" else {"vote_average": score}
            self.repo.cache_metadata(provider, str(tid), json.dumps(payload), None)
        return self.repo.title_credits(job)[0]["person_id"]

    def results(self, **options):
        return directory(self.repo, PeopleQuery(**options))

    def test_defaults_hide_one_off_and_episode_only_staff_but_search_includes_them(self):
        shared = [person(1, "Sam"), person(2, "Zoë", "Key Animation"),
                  person(3, "Lee", "Director", episode=True)]
        self.add("First", *shared, person(4, "Alex", "Music"), library="tv")
        self.add("Second", *shared, library="cartoons")
        self.assertEqual([p["display_name"] for p in self.results().cards], ["Sam"])
        self.assertEqual(self.results(hide_singles=False).total, 2)
        self.assertEqual(self.results(all_staff=True).total, 4)
        self.assertEqual(self.results(search="  ZOË  ").cards[0]["role_name"], "Key Animation")
        self.assertEqual(self.results(search="lee").total, 1)
        self.assertEqual(self.results(search="alex", library="cartoons").total, 0)
        self.assertEqual(self.results(search="alex", role="composer").total, 1)

    def test_linked_profiles_aliases_and_distinct_library_roles(self):
        a = self.add("A", person(1, "佐藤", "Music"), library="anime")
        b = self.add("B", person(1, "Sato", "Original Music Composer"), library="movies")
        self.add("C", person(1, "Sato", "Creator"), library="cartoons")
        self.assertEqual(self.results(role="composer").total, 0)
        self.repo.link_profiles(a, b)
        linked = self.results(role="composer").cards[0]
        self.assertEqual((linked["person_id"], linked["titles"], len(linked["profiles"])), (a, 2, 2))
        self.assertEqual(self.results(search="Sato", library="anime").total, 1)
        self.assertEqual(self.results(search="佐藤", library="movies").total, 1)
        self.assertEqual(self.results().cards[0]["titles"], 3)
        self.repo.unlink_profile(a, "tmdb")
        self.assertEqual(self.results(role="composer").total, 0)

    def test_titles_not_jobs_determine_rating_and_presence(self):
        self.add("A", person(1, "Alpha"), person(1, "Alpha", "Producer"), score=9)
        self.add("B", person(1, "Alpha"), score=6)
        self.add("C", person(1, "Alpha"), score=6)
        self.add("D", person(1, "Alpha"), person(2, "Beta"))
        self.add("E", person(2, "Beta"))
        self.add("F", person(3, "Gamma"), score=10)
        self.add("G", person(3, "Gamma"), score=8)
        ordered = self.results(sort="rating").cards
        self.assertEqual([(c["display_name"], c["rating"]) for c in ordered],
                         [("Gamma", 9), ("Alpha", 7), ("Beta", None)])
        self.assertEqual(self.results().cards[0]["titles"], 4)
        self.assertEqual([p["display_name"] for p in self.results(sort="name").cards],
                         ["Alpha", "Beta", "Gamma"])
        self.assertEqual(self.results(role="producer").total, 0)

    def test_rematch_and_removed_files_cannot_inflate_results(self):
        self.add("First", person(1, "Alex", "Screenplay"))
        self.add("Second", person(1, "Alex", "Writer"))
        self.assertEqual(self.results(role="writer").total, 1)
        self.repo.set_metadata_override("movies", "first", "tmdb", "500")
        self.assertEqual(self.results().total, 0)
        self.assertEqual(self.results(all_staff=True).cards[0]["titles"], 1)
        with self.repo.connection as db:
            db.execute("DELETE FROM media_files")
        self.assertEqual(self.results(all_staff=True).total, 0)

    def test_same_name_does_not_merge_and_pages_are_stable(self):
        self.add("Crowd", *(person(i, "Taylor") for i in range(1, PAGE_SIZE + 3)))
        first = self.results(all_staff=True)
        last = self.results(all_staff=True, page=999)
        self.assertEqual((first.total, first.pages, last.page), (PAGE_SIZE + 2, 2, 1))
        self.assertEqual(len(first.cards), PAGE_SIZE)
        self.assertEqual(len(last.cards), 2)
        self.assertEqual(len({c["person_id"] for c in first.cards + last.cards}), first.total)


class PeopleInteractionTests(TestCase):
    def test_back_returns_to_filtered_people_without_rebuilding_the_grid(self):
        from seru.ui.navigation import NavigationMixin
        window = Mock(active_view="people")
        window.show_people = lambda **opts: NavigationMixin.show_people(window, **opts)
        window.people_page.dirty = False
        window.people_page.search = "Sato"
        NavigationMixin.show_tag_page(window, "person", "9")
        window.tag_results_page.show_tag.assert_called_once_with("person", "9", None)
        NavigationMixin._tag_page_back(window)
        self.assertEqual(window.active_view, "people")
        window.stack.set_visible_child_name.assert_called_with("people")
        window.search.set_text.assert_called_with("Sato")
        window.people_page.reload.assert_not_called()

    def test_bounded_portraits_ignore_old_pages_and_offscreen_cards(self):
        from seru.ui.people import PeoplePage
        page = Mock(_running=0, _generation=1)
        adjustment = page.scroll.get_vadjustment.return_value
        adjustment.get_value.return_value, adjustment.get_page_size.return_value = 0, 500
        page._pending = []
        for y in (600, 10, 30, 50, 90):
            button, bounds = Mock(), Mock()
            bounds.get_y.return_value, bounds.get_height.return_value = y, 100
            button.compute_bounds.return_value = True, bounds
            page._pending.append((button, Mock(), ("url",)))
        portraits = [entry[1] for entry in page._pending]
        with patch("seru.ui.people.run_in_daemon_thread") as run:
            PeoplePage._load_visible(page)
            self.assertEqual(run.call_count, 3)
            run.call_args_list[0].args[1](("first",))
            portraits[1].set_custom_image.assert_called_once_with("first")
            page._generation += 1
            run.call_args_list[1].args[1](("stale",))
            portraits[2].set_custom_image.assert_not_called()
            portraits[0].set_custom_image.assert_not_called()
