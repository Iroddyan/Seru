"""Check Favorites guidance against its control labels without requiring a display."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class FavoritesCopyTests(unittest.TestCase):
    def test_ranking_alone_controls_empty_state_outside_editing(self):
        from seru.ui.personal_favorites import PersonalFavoritesPage

        for ranked, starred, editing, missing, expected in (
                (False, False, False, False, "empty"),
                (False, True, False, False, "results"),
                (False, False, True, False, "results"),
                (True, False, False, True, "results"),
                (True, False, True, False, "results")):
            with self.subTest(ranked=ranked, starred=starred, editing=editing):
                page = SimpleNamespace(
                    _has_entries=ranked, _editing=editing, _edit_widgets=[Mock()],
                    _has_starred=starred, _all_missing=missing,
                    _library_filter=None,
                    _loading=False, _load_error=False,
                    add_menu=Mock(), rank_hint=Mock(), content=Mock())
                PersonalFavoritesPage._sync_edit_mode(page)
                page.content.set_visible_child_name.assert_called_once_with(expected)
                page.add_menu.set_visible.assert_called_once_with(editing)
                page.rank_hint.set_visible.assert_called_once_with(
                    (not ranked and (editing or starred)) or missing)

    def test_guidance_names_the_actual_ranking_controls(self):
        source = Path(__file__).resolve().parents[1] / "seru/ui/personal_favorites.py"
        module = ast.parse(source.read_text(encoding="utf-8"))
        page = next(node for node in module.body
                    if isinstance(node, ast.ClassDef) and node.name == "PersonalFavoritesPage")
        constructor = next(node for node in page.body
                           if isinstance(node, ast.FunctionDef) and node.name == "__init__")
        # Inspect the strings passed to the widgets themselves, rather than a copy
        # of the wording that could drift independently of the page.
        calls = {ast.unparse(node.targets[0]): node.value for node in constructor.body
                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)}

        def keyword(target, name):
            return ast.literal_eval(next(item.value for item in calls[target].keywords
                                         if item.arg == name))

        add_label = keyword("self.add_menu", "label")
        start_label = keyword("start", "label")
        description = keyword("self.empty", "description")
        hint = ast.literal_eval(calls["self.rank_hint"].args[0])
        self.assertEqual(add_label, "Add Title…")
        self.assertEqual(start_label, "Start Ranking")
        self.assertIn(start_label, description)
        self.assertIn(add_label, hint)
        self.assertNotIn("personal_favorites.json", description)
        starred_action = next(node for node in ast.walk(page)
                              if isinstance(node, ast.Call)
                              and isinstance(node.func, ast.Attribute)
                              and node.func.attr == "_add_menu_button")
        self.assertIn(ast.literal_eval(starred_action.args[1]), hint)
