"""Offline provider, cache, filmography and title presentation checks."""
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import Mock, patch

import test_progress as fixtures
import test_title_transfer as transfer
from seru.database.repository import LibraryRepository
from seru.database.schema import USER_SCHEMA_VERSION
from seru.metadata.credits import (Credit, CreditBatch, fetch_credits, hero_rows, normalize_role,
                                   tmdb_credits)
from seru.metadata.credit_sync import refresh_credits
from seru.metadata.detail_backfill import backfill_details


def staff(pid="1", name="Alex", role="Director"):
    return Credit(pid, name, normalize_role(role), role)


def page(edges, more=False):
    return {"data": {"Media": {"id": 12, "staff": {"edges": edges,
            "pageInfo": {"hasNextPage": more}}}}}


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("seru.metadata.credits._request",
                                side_effect=lambda provider, call, stop: call()))

    def test_anilist_pages_and_first_page_preview(self):
        preview = Mock()
        responses = [page([{"role": "Co-Director", "node": {"id": 7, "name": {"full": "A"}}}], True),
                     page([{"role": "音楽", "node": {"id": 8, "name": {"native": "B"}}}])]
        with patch("seru.metadata.credits._http_json", side_effect=responses) as request:
            batch = fetch_credits("anilist", "12", "series", "", preview=preview)
        self.assertEqual([c.role for c in batch.credits], ["director", "composer"])
        self.assertEqual(batch.credits[1].raw_role, "音楽")
        self.assertFalse(batch.partial)
        preview.assert_called_once_with(CreditBatch(batch.credits[:1], True))
        self.assertEqual([call.args[1]["variables"]["page"] for call in request.call_args_list], [1, 2])

    def test_anilist_incomplete_response_is_never_definitive_empty(self):
        first = page([{"role": "Music", "node": {"id": 3, "name": {"full": "A"}}}], True)
        with patch("seru.metadata.credits._http_json", side_effect=[first, OSError()]):
            batch = fetch_credits("anilist", "12", "movie", "")
            self.assertTrue(batch.partial)
            self.assertEqual(len(batch.credits), 1)
        with patch("seru.metadata.credits._http_json", return_value={"data": {"Media": None}}):
            with self.assertRaises(ValueError):
                fetch_credits("anilist", "12", "movie", "")
        for payload in (page([None]), dict(page([]), errors=[{}]), page([], more=True)):
            with patch("seru.metadata.credits._http_json", return_value=payload):
                self.assertTrue(fetch_credits("anilist", "12", "series", "").partial)

    def test_tmdb_series_jobs_creator_and_movie_with_same_numeric_id(self):
        show = {"id": 12, "number_of_episodes": 12, "created_by": [{"id": 5, "name": "Alex"}],
                "aggregate_credits": {"crew": [
                    {"id": 2, "name": "Ben", "department": "Directing",
                     "jobs": [{"job": "Director", "episode_count": 1}]},
                    {"id": 5, "name": "Alex", "department": "Writing",
                     "jobs": [{"job": "Writer", "episode_count": 12},
                              {"job": "Director", "episode_count": 7}]}]}}
        film = {"id": 12, "credits": {"crew": [
            {"id": 5, "name": "Alex", "job": "Original Music Composer", "department": "Sound"}]}}
        with patch("seru.metadata.credits.TMDBProvider._request", side_effect=[show, film]) as request:
            series = fetch_credits("tmdb", "12", "series", "fixture")
            movie = fetch_credits("tmdb", "12", "movie", "fixture")
        self.assertEqual([c.args for c in request.call_args_list], [
            ("/tv/12", {"append_to_response": "aggregate_credits"}),
            ("/movie/12", {"append_to_response": "credits"})])
        self.assertEqual([c.role for c in series.credits], ["writer", "director", "director", "creator"])
        self.assertEqual(series.credits[1].episodes, 7)
        self.assertFalse(series.credits[1].episode_only)
        self.assertTrue(series.credits[2].episode_only)
        self.assertEqual(movie.credits[0].role, "composer")
        self.assertFalse(movie.partial or series.partial)

    def test_tmdb_incomplete_and_empty(self):
        self.assertEqual(tmdb_credits({"credits": {"crew": []}}, True), CreditBatch(()))
        with self.assertRaises(ValueError):
            tmdb_credits({"aggregate_credits": None, "created_by": []}, False)
        self.assertTrue(tmdb_credits({"created_by": [{"id": 3, "name": "C"}]}, False).partial)
        self.assertTrue(tmdb_credits({"credits": {"crew": [{"id": None, "name": "A"}]}}, True).partial)

    def test_role_variants_and_no_false_positives(self):
        cases = {"Co‑Director": "director", " Series   Composition ": "series_composition",
                 "Music (joint)": "composer", "脚本": "screenplay", "原作": "original_story",
                 "Director (eps 1-3)": "episode_director", "Co-Producer": "producer",
                 "Script (ep 2)": "other", "Animation Director": "other",
                 "Music Producer": "other", "Sound Director": "other", "Theme Song Music": "other"}
        self.assertEqual({k: normalize_role(k) for k in cases}, cases)

    def test_four_library_priorities_and_creator_deduplication(self):
        expected = {"anime": ["Directors", "Original Story", "Series Composition", "Music"],
                    "tv": ["Creators", "Writers", "Directors", "Music"],
                    "movies": ["Directors", "Writers", "Producers", "Music"],
                    "cartoons": ["Directors", "Creators", "Writers", "Music"]}
        roles = ["creator", "director", "producer", "composer", "screenplay", "original_story",
                 "series_composition", "episode_director", "executive_producer"]
        rows = [dict(role_type=r, person_id=i, is_primary=True) for i, r in enumerate(roles)]
        rows += [dict(role_type="writer", person_id=0, is_primary=True), rows[1]]
        for library, labels in expected.items():
            result = hero_rows(library, rows)
            self.assertEqual([label for label, _ in result], labels)
            self.assertEqual(len(dict(result)["Directors"]), 1)
            if library in ("tv", "cartoons"):
                self.assertEqual([p["person_id"] for p in dict(result)["Writers"]], [4])
        self.assertIn("Screenplay", dict(hero_rows("anime", rows[:6])))

    def test_name_overflow_reserves_the_correct_count(self):
        from seru.ui.credits import visible_names
        self.assertEqual(visible_names([90, 80, 100], 5, 420, lambda n: 70), 3)
        self.assertEqual(visible_names([90, 80, 100], 5, 270, lambda n: 60 if n == 3 else 100), 2)
        self.assertEqual(visible_names([90, 80, 100], 3, 120, lambda n: 65), 1)
        self.assertEqual(visible_names([], 0, 0, lambda n: 65), 0)

    def test_separators_follow_visible_names_on_resize(self):
        from seru.ui.credits import HeroCredits

        def widget(width):
            item = Mock()
            item.measure.return_value.natural = width
            item.measure.return_value.minimum = 20
            return item

        buttons = [widget(80) for _ in range(3)]
        dots = [widget(8), widget(8)]
        more = widget(40)
        hero = Mock()
        hero._links.get_spacing.return_value = 10
        hero._spacer.get_height.return_value = 80
        hero._rows = [(widget(0), widget(70), buttons, more, 4, dots)]
        for available, count in ((332, 3), (331, 2), (231, 1), (332, 3)):
            hero._spacer.get_width.return_value = 70 + 12 + available
            HeroCredits._fit(hero)
            for i, dot in enumerate(dots):
                dot.set_visible.assert_called_with(i < count - 1)
            more.set_label.assert_called_with(f"+{4 - count} more")

    def test_credit_rows_reserve_the_same_vertical_gap_as_the_hero(self):
        from seru.ui.credits import HeroCredits

        hero = Mock()
        hero._links.get_spacing.return_value = 10
        hero._spacer.get_width.return_value = 600
        hero._rows = []
        for _ in range(4):
            row, label, name = Mock(), Mock(), Mock()
            row.measure.return_value.minimum = 20
            label.measure.return_value.natural = 100
            name.measure.return_value.natural = 80
            hero._rows.append((row, label, [name], Mock(), 1, []))
        for height, visible in ((110, 4), (109, 3), (80, 3), (79, 2)):
            hero._spacer.get_height.return_value = height
            HeroCredits._fit(hero)
            for index, (row, *_) in enumerate(hero._rows):
                row.set_visible.assert_called_with(index < visible)


class CreditCacheTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ProgressTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.repo = self.f.repo

    def match(self, library="anime", key="example", provider=None, pid="12"):
        self.f.index(key.title(), library=library, name=key + ".mkv")
        provider = provider or ("anilist" if library == "anime" else "tmdb")
        self.repo.set_metadata_match(library, key, provider, pid)
        self.repo.cache_metadata(provider, pid, '{"seru_details_cached":true}', None)
        return self.repo.credit_job(library, key, "movie" if library == "movies" else "series")

    def save(self, job, *credits):
        token = self.repo.claim_credits(job)
        self.assertIsNotNone(token)
        return self.repo.save_credits(job, token, CreditBatch(credits))

    def person(self, job):
        return self.repo.title_credits(job)[0]["person_id"]

    def expire(self):
        with self.repo.user_connection as db:
            db.execute("UPDATE credit_fetch_state SET retry_at=0")

    def test_empty_pending_unsupported_credential_and_retry(self):
        job = self.match()
        self.assertEqual(self.repo.credit_state(job)["status"], "pending")
        self.assertEqual(self.save(job), "empty")
        self.assertFalse(self.repo.credits_due(job))
        self.assertTrue(self.repo.credits_due(job, self.repo.credit_state(job)["retry_at"]))
        local = self.match("cartoons", provider="local")
        self.assertEqual(refresh_credits(self.repo, local, ""), "unsupported")
        self.assertFalse(self.repo.credits_due(local))
        film = self.match("movies")
        self.assertEqual(refresh_credits(self.repo, film, ""), "credential")
        self.assertTrue(self.repo.credits_due(film))

    def test_partial_and_failed_refresh_preserve_cache_until_complete(self):
        job = self.match()
        self.save(job, staff())
        self.expire()
        batch = CreditBatch((staff("2", "Bee", "Music"),), True)
        with patch("seru.metadata.credit_sync.fetch_credits", return_value=batch):
            self.assertEqual(refresh_credits(self.repo, job, ""), "partial")
        self.assertEqual(len(self.repo.title_credits(job)), 2)
        self.assertFalse(self.repo.credits_due(job))
        self.expire()
        with patch("seru.metadata.credit_sync.fetch_credits", side_effect=OSError("offline")):
            self.assertEqual(refresh_credits(self.repo, job, ""), "failed")
        self.assertEqual(self.repo.credit_state(job)["attempts"], 2)
        self.assertEqual(len(self.repo.title_credits(job)), 2)
        self.expire()
        self.save(job, staff())
        self.assertEqual(len(self.repo.title_credits(job)), 1)
        self.assertEqual(self.repo.credit_state(job)["attempts"], 0)

    def test_preview_lease_and_rematch_reject_stale_response(self):
        job = self.match()
        token = self.repo.claim_credits(job)
        with closing(LibraryRepository(self.f.database)) as other:
            self.assertIsNone(other.claim_credits(job))
            self.repo.save_credits(job, token, CreditBatch((staff(),), True), preview=True)
            self.assertIsNone(other.claim_credits(job))
            pid = self.person(job)
            other.set_metadata_match(*job[:2], "anilist", "45")
        new = self.repo.credit_job(*job[:2], job.kind)
        self.assertEqual(self.repo.save_credits(job, token, CreditBatch(())), "obsolete")
        self.assertEqual(self.repo.title_credits(new), [])
        self.assertEqual(self.repo.filmography(pid), [])
        self.save(new, staff("2"))
        self.assertNotEqual(self.person(new), pid)

    def test_provider_scoped_identity_reversible_cross_library_links(self):
        anime, tv, film, cartoon = [self.match(lib) for lib in ("anime", "tv", "movies", "cartoons")]
        self.save(anime, staff(role="Music"), staff(role="Key Animation"))
        self.save(tv, staff(role="Original Music Composer"))
        self.save(film, staff(), staff("2"))
        self.save(cartoon, staff(role="Creator"))
        a, b = self.person(anime), self.person(tv)
        self.assertNotEqual(a, b)
        self.assertEqual(len(self.repo.filmography(b)), 3)
        self.assertEqual(len(self.repo.profile_candidates("anilist", "alex")), 2)
        with self.assertRaises(ValueError):
            self.repo.link_profiles(b, self.repo.title_credits(film)[1]["person_id"])
        self.repo.link_profiles(a, b)
        cards = {r["library_type"]: r["credit_roles"] for r in self.repo.filmography(a)}
        self.assertEqual(cards, {"tv": ("composer",), "anime": ("composer", "other:Key Animation"),
                                 "movies": ("director",), "cartoons": ("creator",)})
        self.assertEqual(self.person(tv), a)
        new = self.repo.unlink_profile(a, "tmdb")
        self.assertEqual(self.person(tv), new)
        self.assertEqual(len(self.repo.filmography(a)), 1)
        self.assertEqual(len(self.repo.filmography(new)), 3)

    def test_index_rebuild_resolves_new_title_id(self):
        job = self.match()
        self.save(job, staff())
        pid = self.person(job)
        self.repo.close()
        self.f.database.unlink()
        self.repo = self.f.repo = LibraryRepository(self.f.database)
        self.f.index("Another")
        self.assertEqual(self.repo.filmography(pid), [])
        title, *_ = self.f.index("Example", library="anime")
        self.assertEqual(self.repo.filmography(pid)[0]["title_id"], title)

    def test_backfill_independent_of_cached_details_and_idempotent(self):
        jobs = [self.match(lib) for lib in ("anime", "cartoons", "tv", "movies")]
        callback = Mock()
        with patch("seru.metadata.credit_sync.fetch_credits", return_value=CreditBatch((staff(),))) as fetch:
            report = backfill_details(self.f.database, None, self.f.root, credential="key", on_result=callback)
            again = backfill_details(self.f.database, None, self.f.root, credential="key")
        self.assertEqual((report.fetched, report.credits, again.credits, fetch.call_count), (0, 4, 0, 4))
        self.assertEqual({call.args[0].credit_job for call in callback.call_args_list}, set(jobs))

    def test_kitsu_fallback_requires_a_matching_tmdb_kind_and_respects_overrides(self):
        job = self.match(provider="kitsu")
        with self.repo.user_connection as db:
            db.execute("""INSERT INTO metadata_backdrops
                (library_type,title_key,tmdb_kind,tmdb_id,status) VALUES (?,?,'tv',42,'none')""", job[:2])
        self.assertEqual(self.repo.credit_job(*job[:2], "movie").provider, "kitsu")
        fallback = self.repo.credit_job(*job[:2], "series")
        self.assertEqual((fallback.provider, fallback.provider_id), ("tmdb", "42"))
        self.repo.set_metadata_override(*job[:2], "local", "123")
        self.assertEqual(self.repo.credit_job(*job[:2], "series").provider, "local")

    def test_cancelled_preview_is_immediately_resumable(self):
        job = self.match()
        def cancel(provider, pid, kind, credential, stop, preview):
            preview(CreditBatch((staff(),), True))
            raise InterruptedError
        with patch("seru.metadata.credit_sync.fetch_credits", side_effect=cancel):
            self.assertEqual(refresh_credits(self.repo, job, ""), "cancelled")
        self.assertTrue(self.repo.credits_due(job))
        self.assertEqual(self.repo.credit_state(job)["attempts"], 0)
        self.assertEqual(len(self.repo.title_credits(job)), 1)

    def test_backfill_provider_outage_leaves_other_libraries_available(self):
        for i in range(5):
            self.match("tv", f"series{i}", pid=str(i))
        anime = self.match()
        def fetch(provider, *_):
            if provider == "tmdb":
                raise OSError
            return CreditBatch((staff(),))
        with patch("seru.metadata.credit_sync.fetch_credits", side_effect=fetch):
            report = backfill_details(self.f.database, None, self.f.root, credential="key")
        self.assertEqual((report.failed, report.deferred, report.credits), (3, 2, 1))
        self.assertEqual(self.repo.credit_state(anime)["status"], "complete")

    def test_cartoon_movie_and_series_use_their_actual_kind(self):
        fixture = transfer.TitleTransferTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for title, is_movie in (("Film", True), ("Series", False)):
            fixture.index("cartoons", title, title + ".mkv", movie=is_movie)
            fixture.repo.set_metadata_match("cartoons", title.lower(), "tmdb", "27")
        fixture.repo.cache_metadata("tmdb", "27", '{"seru_details_cached":true}', None)
        with patch("seru.metadata.credit_sync.fetch_credits", return_value=CreditBatch(())) as fetch:
            backfill_details(fixture.root / "index.db", None, fixture.root, credential="key")
        self.assertCountEqual([call.args[2] for call in fetch.call_args_list], ["series", "movie"])

    def test_verified_title_transfer_moves_staff_and_refresh_marker_together(self):
        fixture = transfer.TitleTransferTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        proof, *_ = fixture.prepare()
        repo = fixture.repo
        job = repo.credit_job("tv", "example", "series")
        repo.save_credits(job, repo.claim_credits(job), CreditBatch((staff(),)))
        repo.transfer_title_associations(proof, ("cartoons", "renamed"))
        moved = repo.credit_job("cartoons", "renamed", "series")
        self.assertEqual(repo.title_credits(job), [])
        self.assertEqual(repo.credit_state(moved)["status"], "complete")
        self.assertEqual(repo.title_credits(moved)[0]["display_name"], "Alex")

    def test_migration_preserves_existing_matches_and_is_idempotent(self):
        job = self.match()
        self.repo.close()
        with closing(sqlite3.connect(self.f.root / "user.db")) as db:
            for name in ("media_credits", "person_provider_ids", "people", "credit_fetch_state"):
                db.execute(f"DROP TABLE {name}")
        for _ in range(2):
            with closing(LibraryRepository(self.f.database)) as repo:
                self.assertEqual(repo.credit_job(*job[:2], job.kind), job)
                self.assertEqual(repo.credit_state(job)["status"], "pending")
                self.assertEqual(repo.user_connection.execute("PRAGMA user_version").fetchone()[0],
                                 USER_SCHEMA_VERSION)
                self.assertEqual(repo.user_connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(len(list(self.f.root.glob("user.db.backup-*"))), 1)
