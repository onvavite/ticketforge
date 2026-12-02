"""Tests for :mod:`ticketforge.investigate`: the "Codebase Wisdom" search."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import DEMO_APP, TicketForgeTestCase, ticket_file

from ticketforge.investigate import (
    DEFAULT_EXCLUDES,
    IndexResult,
    Investigation,
    SymbolRecord,
    index_directory,
    investigation_from_ticket,
    investigation_markdown,
    iter_python_files,
    load_investigation_artifact,
    save_investigation,
    score_file,
    score_symbol,
    search_codebase,
    tokenize,
)
from ticketforge.intake import intake_from_file


class IndexingTests(TicketForgeTestCase):
    """The static ``ast`` index of a repository."""

    def test_python_files_are_found_in_a_stable_order(self) -> None:
        self.make_repo({"b.py": "x = 1\n", "pkg/a.py": "y = 2\n", "notes.txt": "ignored\n"})
        found = iter_python_files(self.root / "repo-src")
        self.assertEqual(
            [path.relative_to(self.root / "repo-src").as_posix() for path in found],
            ["b.py", "pkg/a.py"],
        )

    def test_excluded_directories_are_skipped(self) -> None:
        self.make_repo(
            {"keep.py": "x = 1\n", "__pycache__/skip.py": "y = 1\n", ".venv/skip.py": "z = 1\n"}
        )
        found = [path.name for path in iter_python_files(self.root / "repo-src")]
        self.assertEqual(found, ["keep.py"])
        self.assertIn("__pycache__", DEFAULT_EXCLUDES)

    def test_missing_root_yields_no_file(self) -> None:
        self.assertEqual(iter_python_files(self.root / "absent"), [])

    def test_index_collects_symbols_and_their_docstrings(self) -> None:
        repo = self.make_repo(
            {
                "mod.py": (
                    '"""Module docstring."""\n\n\ndef login_user(name):\n'
                    '    """Log a user in."""\n    return name\n\n\nclass Session:\n'
                    '    """One session."""\n\n    def logout(self):\n        return True\n'
                )
            }
        )
        index = index_directory(repo)
        self.assertEqual(index.files, ["mod.py"])
        names = [symbol.name for symbol in index.symbols]
        self.assertIn("login_user", names)
        self.assertIn("Session", names)
        self.assertIn("Session.logout", names)
        kinds = {symbol.name: symbol.kind for symbol in index.symbols}
        self.assertEqual(kinds["login_user"], "function")
        self.assertEqual(kinds["Session.logout"], "method")
        docstrings = {symbol.name: symbol.docstring for symbol in index.symbols}
        self.assertEqual(docstrings["login_user"], "Log a user in.")

    def test_index_records_a_syntax_error_instead_of_raising(self) -> None:
        repo = self.make_repo({"broken.py": "def f(:\n    pass\n", "ok.py": "x = 1\n"})
        index = index_directory(repo)
        self.assertEqual(len(index.errors), 1)
        self.assertIn("broken.py", index.errors[0])
        self.assertEqual(index.files, ["broken.py", "ok.py"])

    def test_index_symbols_carry_their_line_range(self) -> None:
        repo = self.make_repo({"mod.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n"})
        index = index_directory(repo)
        self.assertEqual([(s.name, s.lineno, s.end_lineno) for s in index.symbols], [("a", 1, 2), ("b", 5, 6)])

    def test_index_result_serialises(self) -> None:
        result = IndexResult(root="/tmp")
        payload = result.to_dict()
        self.assertEqual(payload["files"], [])
        self.assertEqual(payload["symbols"], [])


class TokenizeAndScoreTests(TicketForgeTestCase):
    """Keyword extraction and scoring."""

    def test_tokenize_drops_short_words_and_stopwords(self) -> None:
        self.assertEqual(tokenize("The login of a user is broken"), ["login", "user", "broken"])

    def test_tokenize_de_duplicates(self) -> None:
        self.assertEqual(tokenize("login login login"), ["login"])

    def test_score_symbol_rewards_an_exact_name_match(self) -> None:
        symbol = SymbolRecord(name="login", kind="function", file="a.py", lineno=1, end_lineno=2, docstring="")
        score, why = score_symbol(symbol, ["login"])
        self.assertEqual(score, 6.0)
        self.assertIn("name matches", why)

    def test_score_symbol_rewards_a_partial_match(self) -> None:
        symbol = SymbolRecord(name="login_user", kind="function", file="a.py", lineno=1, end_lineno=2, docstring="")
        score, _ = score_symbol(symbol, ["login"])
        self.assertEqual(score, 3.0)

    def test_score_symbol_rewards_a_docstring_match(self) -> None:
        symbol = SymbolRecord(name="helper", kind="function", file="a.py", lineno=1, end_lineno=2, docstring="Login helper")
        score, why = score_symbol(symbol, ["login"])
        self.assertEqual(score, 1.0)
        self.assertIn("docstring", why)

    def test_score_symbol_without_any_match_is_zero(self) -> None:
        symbol = SymbolRecord(name="helper", kind="function", file="a.py", lineno=1, end_lineno=2, docstring="Unrelated")
        self.assertEqual(score_symbol(symbol, ["login"]), (0.0, ""))

    def test_score_file_rewards_a_matching_stem(self) -> None:
        self.assertEqual(score_file("login.py", [], ["login"]), 4.0)
        self.assertEqual(score_file("other.py", [6.0], ["login"]), 6.0)


class SearchTests(TicketForgeTestCase):
    """:func:`search_codebase` and its artifacts."""

    def build_index(self) -> tuple[IndexResult, Path]:
        repo = self.make_repo(
            {
                "login.py": (
                    '"""Login helpers."""\n\n\ndef login_user(name):\n'
                    '    """Log a user in."""\n    return name\n\n\ndef unrelated():\n'
                    '    """Nothing to see."""\n    return 0\n'
                ),
                "other.py": '"""Unrelated module."""\n\n\ndef helper():\n    return 1\n',
            }
        )
        return index_directory(repo), repo

    def test_relevant_files_and_symbols_are_ranked(self) -> None:
        index, repo = self.build_index()
        investigation = search_codebase(index, ["login"], ticket_id="T-1", root=str(repo))
        self.assertEqual(investigation.relevant_files, ["login.py"])
        self.assertEqual([symbol.name for symbol in investigation.symbols], ["login_user"])
        self.assertEqual(len(investigation.snippets), 1)
        self.assertEqual(investigation.snippets[0].symbol, "login_user")
        self.assertIn("login_user", investigation.snippets[0].text)
        self.assertEqual(investigation.ticket_id, "T-1")

    def test_a_snippet_reports_why_it_matched(self) -> None:
        index, repo = self.build_index()
        investigation = search_codebase(index, ["login_user"], root=str(repo))
        self.assertTrue(investigation.snippets[0].why)

    def test_an_unrelated_keyword_finds_nothing(self) -> None:
        index, repo = self.build_index()
        investigation = search_codebase(index, ["zzzzz"], root=str(repo))
        self.assertEqual(investigation.relevant_files, [])
        self.assertEqual(investigation.symbols, [])
        self.assertIn("0 relevant file(s)", investigation.summary)

    def test_limits_are_respected(self) -> None:
        index, repo = self.build_index()
        investigation = search_codebase(index, ["login", "helper"], root=str(repo), max_symbols=1, max_snippets=1, max_files=1)
        self.assertLessEqual(len(investigation.symbols), 1)
        self.assertLessEqual(len(investigation.snippets), 1)
        self.assertLessEqual(len(investigation.relevant_files), 1)

    def test_investigation_markdown_holds_every_section(self) -> None:
        index, repo = self.build_index()
        investigation = search_codebase(index, ["login"], ticket_id="T", root=str(repo))
        markdown = investigation_markdown(investigation)
        for section in (
            "# Codebase Wisdom",
            "## Summary",
            "## Relevant files",
            "## Symbols",
            "## Snippets",
        ):
            self.assertIn(section, markdown)
        self.assertIn("`login_user`", markdown)

    def test_index_errors_are_listed_in_the_markdown(self) -> None:
        repo = self.make_repo({"broken.py": "def f(:\n"})
        index = index_directory(repo)
        self.assertIn("## Index errors", investigation_markdown(search_codebase(index, [], root=str(repo))))

    def test_save_and_load_round_trip(self) -> None:
        index, repo = self.build_index()
        investigation = search_codebase(index, ["login"], ticket_id="T-9", root=str(repo))
        json_path, markdown_path = save_investigation(investigation, self.workdir)
        self.assertTrue(json_path.is_file())
        self.assertTrue(markdown_path.is_file())
        restored = load_investigation_artifact(self.workdir)
        self.assertEqual(restored.ticket_id, "T-9")
        self.assertEqual(restored.keywords, ["login"])
        self.assertEqual([s.name for s in restored.symbols], [s.name for s in investigation.symbols])
        self.assertEqual(len(restored.snippets), len(investigation.snippets))
        self.assertIsInstance(restored, Investigation)

    def test_missing_artifact_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_investigation_artifact(self.workdir)

    def test_investigation_from_the_demo_ticket(self) -> None:
        ticket = intake_from_file(ticket_file("001-bug-login.json"))
        investigation = investigation_from_ticket(ticket, DEMO_APP)
        self.assertEqual(investigation.ticket_id, "001")
        self.assertIn("todo.py", investigation.relevant_files)
        self.assertIn("complete", investigation.keywords)
        self.assertTrue(any(symbol.name == "complete" for symbol in investigation.symbols))
        self.assertEqual(investigation.errors, [])