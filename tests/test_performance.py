"""Release comparison policy and full page SQL budgets."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

from scripts import benchmark_pages as bench
from scripts.performance.fixture import LIBRARIES, PAGES
from test_ui_m2 import HAS_DISPLAY


class PerformanceTests(unittest.TestCase):
    def test_five_alternating_pairs_flag_only_over_twenty_percent(self):
        def measure(source):
            return {key: dict(us=100 if source == "old" else value, sql=1)
                    for key, value in (("launch", 120), ("first/home", 121),
                                       ("return/home", 99))}

        with patch.object(bench, "sample", side_effect=measure) as sample:
            report = bench.compare("old", "new")
        self.assertEqual(sample.call_args_list, [call("old"), call("new")] * 5)
        self.assertEqual(report["warnings"], ["first/home"])

    def test_outlier_is_recorded_but_does_not_control_median(self):
        runs = [{"launch": dict(us=t, sql=n)} for n, t in enumerate([102, 1000, 99, 98, 100])]
        self.assertEqual(bench.summarize(runs)["launch"],
                         dict(median_us=100, min_us=98, max_us=1000, sql_limit=4))
        with self.assertRaises(ValueError):
            bench.summarize(runs + [{}])

    def test_failed_comparison_stops_rpm_before_replacing_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            shutil.copy(bench.ROOT / "scripts/build-rpm.sh", scripts)
            (scripts / "benchmark_pages.py").write_text("raise SystemExit(17)")
            previous = root / "dist/rpmbuild/previous"
            previous.parent.mkdir(parents=True)
            previous.touch()
            git = scripts / "git"
            git.write_text("#!/bin/sh\necho test-revision\n")
            git.chmod(0o755)
            env = dict(os.environ, PATH=str(scripts) + os.pathsep + os.environ["PATH"])
            result = subprocess.run(["bash", scripts / "build-rpm.sh"], cwd=root, env=env)
            self.assertEqual(result.returncode, 17)
            self.assertTrue(previous.exists())
            self.assertFalse((root / "dist/last-rpm").exists())

    def test_retrieval_sql_limits(self):
        limits = json.loads((bench.PERF / "baseline.json").read_text())["retrieval_sql"]
        self.assertEqual(set(limits), set(PAGES) - {"settings"})
        # Keep the verified release baseline intact until the next release.
        current = {"genres": 2, "studios": 2, "years": 16, "home": 7, "watching": 108,
                   "personal-favorites": 10, "collections": 74}
        for kind in LIBRARIES:
            for side in ("watched", "downloads"):
                current[f"{kind}.{side}"] = 2 if kind == "movies" else 4
        for page, limit in current.items():
            limits[page] = min(limits[page], limit)
        actual = bench.sample(bench.ROOT, "queries")
        self.assertEqual(actual.keys(), limits.keys())
        for key, count in actual.items():
            with self.subTest(view=key):
                self.assertGreater(count, 0)
                self.assertLessEqual(count, limits[key])

    def test_baseline_covers_all_routes(self):
        from seru.config.settings import LIBRARY_TYPES
        from seru.ui.navigation import VIEW_HANDLERS
        self.assertEqual(LIBRARIES, LIBRARY_TYPES)
        self.assertEqual({k for k in PAGES if "." not in k},
                         {"studios" if k == "studio" else k for k in VIEW_HANDLERS})
        keys = {"launch"} | {"first/" + k for k in PAGES if k != "movies.watched"}
        keys.update("return/" + k for k in PAGES)
        self.assertEqual(self.budgets().keys(), keys)

    @staticmethod
    def budgets():
        return json.loads((bench.PERF / "baseline.json").read_text())["views"]

    @unittest.skipUnless(HAS_DISPLAY, "SQL budgets require GTK")
    def test_page_sql_limits(self):
        limits = self.budgets()
        current = {"genres": 15, "studios": 15, "years": 16, "home": 378, "watching": 121,
                   "personal-favorites": 102, "collections": 87}
        for kind in LIBRARIES:
            current[f"{kind}.watched"] = 15 if kind == "movies" else 17
            current[f"{kind}.downloads"] = 16 if kind == "movies" else 18
        for key, row in limits.items():
            page = key.split("/")[-1]
            if key == "launch":
                row["sql_limit"] = min(row["sql_limit"], 57)
            elif page in current:
                row["sql_limit"] = min(row["sql_limit"], current[page])
        actual = bench.sample(bench.ROOT)
        self.assertEqual(actual.keys(), limits.keys())
        for key, row in actual.items():
            with self.subTest(view=key):
                self.assertLessEqual(row["sql"], limits[key]["sql_limit"])
                if limits[key]["sql_limit"]:
                    self.assertGreater(row["sql"], 0, "Missing SQL trace")
