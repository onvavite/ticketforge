"""Stage 2 -- investigate: "Codebase Wisdom", a keyword search over the code.

The stage indexes every ``*.py`` file of a repository with :mod:`ast`, extracts
the functions, methods and classes it declares, and ranks them against the words
of the ticket.  The result is an :class:`Investigation` artifact: the files that
matter, the symbols that matter, and verbatim source snippets that a planner (or
a human) can read without opening the whole repository.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from ticketforge.common import (
    Journal,
    Ticket,
    ensure_dir,
    utc_now,
    write_json,
)

#: Directories that are never indexed.
DEFAULT_EXCLUDES: tuple[str, ...] = ("__pycache__", ".git", ".venv", ".tox", "node_modules")

#: Words that carry no signal when searching code.
STOPWORDS: frozenset[str] = frozenset(
    """
    about after again all also and any are because been before being between both
    but came come does doesnt each else even ever every for from gets give given
    had has have here high how into its itself just like made make many more most
    much must need needs our out over own same should since some still such than
    that the their them then there these they this those through told very want
    was were what when where which while will with within without would your
    """.split()
)

_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(slots=True)
class SymbolRecord:
    """One function, method or class found while indexing."""

    name: str
    kind: str
    file: str
    lineno: int
    end_lineno: int
    docstring: str
    args: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "name": self.name,
            "kind": self.kind,
            "file": self.file,
            "lineno": self.lineno,
            "end_lineno": self.end_lineno,
            "docstring": self.docstring,
            "args": list(self.args),
        }


@dataclass(slots=True)
class Snippet:
    """A verbatim source excerpt that matched the ticket."""

    file: str
    symbol: str
    start: int
    end: int
    score: float
    text: str
    why: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "file": self.file,
            "symbol": self.symbol,
            "start": self.start,
            "end": self.end,
            "score": round(self.score, 2),
            "why": self.why,
            "text": self.text,
        }


@dataclass(slots=True)
class IndexResult:
    """Everything the static index of one repository knows."""

    root: str
    files: list[str] = field(default_factory=list)
    symbols: list[SymbolRecord] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "root": self.root,
            "files": list(self.files),
            "symbols": [symbol.to_dict() for symbol in self.symbols],
            "errors": list(self.errors),
        }


@dataclass(slots=True)
class Investigation:
    """Stage 2 artifact: what the code base has to say about a ticket."""

    ticket_id: str
    keywords: list[str]
    relevant_files: list[str]
    symbols: list[SymbolRecord]
    snippets: list[Snippet]
    summary: str
    root: str
    errors: list[str] = field(default_factory=list)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "ticket_id": self.ticket_id,
            "created_at": self.created_at,
            "root": self.root,
            "keywords": list(self.keywords),
            "relevant_files": list(self.relevant_files),
            "symbols": [symbol.to_dict() for symbol in self.symbols],
            "snippets": [snippet.to_dict() for snippet in self.snippets],
            "summary": self.summary,
            "errors": list(self.errors),
        }


def iter_python_files(root: Path, excludes: Iterable[str] = DEFAULT_EXCLUDES) -> list[Path]:
    """Return every ``*.py`` file below ``root``, deterministically ordered."""
    base = Path(root)
    if not base.exists():
        return []
    blocked = set(excludes)
    return sorted(
        path
        for path in base.rglob("*.py")
        if path.is_file() and not any(part in blocked for part in path.parts)
    )


def _docstring(node: ast.AST) -> str:
    """Return the one-line docstring of ``node``, or an empty string."""
    doc = ast.get_docstring(node, clean=True) or ""
    return doc.splitlines()[0] if doc else ""


def _arg_names(node: Any) -> list[str]:
    """Return the declared argument names of a function-like node."""
    spec = node.args
    names = [arg.arg for arg in (*spec.posonlyargs, *spec.args, *spec.kwonlyargs)]
    if spec.vararg is not None:
        names.append(spec.vararg.arg)
    if spec.kwarg is not None:
        names.append(spec.kwarg.arg)
    return names


def _symbols_from_tree(tree: ast.Module, rel_path: str, max_symbols: int = 400) -> list[SymbolRecord]:
    """Collect the symbols declared by one parsed module."""
    records: list[SymbolRecord] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            records.append(
                SymbolRecord(
                    name=node.name,
                    kind="function",
                    file=rel_path,
                    lineno=node.lineno,
                    end_lineno=getattr(node, "end_lineno", node.lineno),
                    docstring=_docstring(node),
                    args=_arg_names(node),
                )
            )
        elif isinstance(node, ast.ClassDef):
            records.append(
                SymbolRecord(
                    name=node.name,
                    kind="class",
                    file=rel_path,
                    lineno=node.lineno,
                    end_lineno=getattr(node, "end_lineno", node.lineno),
                    docstring=_docstring(node),
                    args=[],
                )
            )
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    records.append(
                        SymbolRecord(
                            name=f"{node.name}.{child.name}",
                            kind="method",
                            file=rel_path,
                            lineno=child.lineno,
                            end_lineno=getattr(child, "end_lineno", child.lineno),
                            docstring=_docstring(child),
                            args=_arg_names(child),
                        )
                    )
        if len(records) >= max_symbols:
            break
    return records


def index_directory(root: Path, excludes: Iterable[str] = DEFAULT_EXCLUDES) -> IndexResult:
    """Index every Python file below ``root`` with :mod:`ast`."""
    base = Path(root)
    result = IndexResult(root=str(base))
    for path in iter_python_files(base, excludes):
        rel = path.relative_to(base).as_posix()
        result.files.append(rel)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, ValueError, OSError, UnicodeDecodeError) as exc:
            result.errors.append(f"{rel}: {exc}")
            continue
        result.symbols.extend(_symbols_from_tree(tree, rel))
    return result


def tokenize(text: str) -> list[str]:
    """Return the meaningful, de-duplicated words of ``text``."""
    words: list[str] = []
    for raw in _WORD_RE.findall(text):
        word = raw.lower()
        if len(word) < 3 or word in STOPWORDS or word in words:
            continue
        words.append(word)
    return words


def score_symbol(symbol: SymbolRecord, keywords: Sequence[str]) -> tuple[float, str]:
    """Score one symbol against the ticket keywords."""
    score = 0.0
    reasons: list[str] = []
    name = symbol.name.lower()
    doc = symbol.docstring.lower()
    for keyword in keywords:
        if keyword == name or keyword == name.split(".")[-1]:
            score += 6.0
            reasons.append(f"name matches {keyword!r}")
        elif keyword in name:
            score += 3.0
            reasons.append(f"name contains {keyword!r}")
        elif keyword in doc:
            score += 1.0
            reasons.append(f"docstring mentions {keyword!r}")
    return score, "; ".join(dict.fromkeys(reasons))


def score_file(rel_path: str, symbol_scores: Sequence[float], keywords: Sequence[str]) -> float:
    """Score a file from its symbol scores and its own name."""
    score = sum(symbol_scores)
    stem = Path(rel_path).stem.lower()
    for keyword in keywords:
        if keyword in stem:
            score += 4.0
    return score


def search_codebase(
    index: IndexResult,
    keywords: Sequence[str],
    *,
    ticket_id: str = "",
    root: str = "",
    max_files: int = 10,
    max_symbols: int = 25,
    max_snippets: int = 12,
) -> Investigation:
    """Rank the indexed symbols and files against ``keywords``."""
    scored: list[tuple[SymbolRecord, float, str]] = []
    file_scores: dict[str, float] = {}
    for symbol in index.symbols:
        score, why = score_symbol(symbol, keywords)
        if score <= 0:
            continue
        scored.append((symbol, score, why))
        file_scores[symbol.file] = file_scores.get(symbol.file, 0.0) + score
    for rel_path in index.files:
        if rel_path not in file_scores:
            bonus = score_file(rel_path, [], keywords)
            if bonus > 0:
                file_scores[rel_path] = bonus

    scored.sort(key=lambda item: (-item[1], item[0].file, item[0].lineno))
    relevant_files = sorted(
        (rel_path for rel_path, score in file_scores.items() if score > 0),
        key=lambda rel: (-file_scores[rel], rel),
    )[:max_files]

    def _read(rel_path: str) -> list[str]:
        try:
            return (Path(root) / rel_path).read_text(encoding="utf-8").splitlines()
        except OSError:  # pragma: no cover - defensive
            return []

    snippets: list[Snippet] = []
    for symbol, score, why in scored[:max_snippets]:
        lines = _read(symbol.file)
        if not lines:
            continue
        start = max(1, symbol.lineno)
        end = min(len(lines), symbol.end_lineno)
        text = "\n".join(lines[start - 1 : end])
        snippets.append(
            Snippet(
                file=symbol.file,
                symbol=symbol.name,
                start=start,
                end=end,
                score=score,
                text=text,
                why=why or "file name matches",
            )
        )

    symbols = [symbol for symbol, _, _ in scored[:max_symbols]]
    summary = (
        f"{len(relevant_files)} relevant file(s), {len(symbols)} matching symbol(s) "
        f"across {len(index.files)} indexed file(s); keywords: {', '.join(keywords) or 'none'}"
    )
    return Investigation(
        ticket_id=ticket_id,
        keywords=list(keywords),
        relevant_files=relevant_files,
        symbols=symbols,
        snippets=snippets,
        summary=summary,
        root=root or str(index.root),
        errors=list(index.errors),
        created_at=utc_now(),
    )


def investigation_from_ticket(ticket: Ticket, repo_dir: Path) -> Investigation:
    """Index ``repo_dir`` and search it with the words of ``ticket``."""
    keywords = tokenize(f"{ticket.title} {ticket.body} {ticket.kind}")
    index = index_directory(repo_dir)
    return search_codebase(
        index,
        keywords,
        ticket_id=ticket.id,
        root=str(repo_dir),
    )


def investigation_markdown(investigation: Investigation) -> str:
    """Render the investigation as a Markdown report."""
    lines: list[str] = [
        "# Codebase Wisdom",
        "",
        f"- Ticket: `{investigation.ticket_id or 'n/a'}`",
        f"- Repository: `{investigation.root}`",
        f"- Generated: {investigation.created_at}",
        f"- Keywords: {', '.join(investigation.keywords) or 'none'}",
        "",
        "## Summary",
        "",
        investigation.summary,
        "",
        "## Relevant files",
        "",
        "| File | Symbols matched |",
        "| --- | --- |",
    ]
    per_file: dict[str, list[str]] = {}
    for symbol in investigation.symbols:
        per_file.setdefault(symbol.file, []).append(f"`{symbol.name}`")
    for rel_path in investigation.relevant_files:
        matched = ", ".join(per_file.get(rel_path, [])) or "-"
        lines.append(f"| `{rel_path}` | {matched} |")

    lines.extend(
        [
            "",
            "## Symbols",
            "",
            "| Symbol | File | Lines | Score | Why |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for snippet in investigation.snippets:
        lines.append(
            f"| `{snippet.symbol}` | `{snippet.file}` | {snippet.start}-{snippet.end} "
            f"| {snippet.score:.1f} | {snippet.why} |"
        )

    lines.extend(["", "## Snippets", ""])
    for snippet in investigation.snippets:
        lines.extend(
            [
                f"### `{snippet.symbol}` ({snippet.file}:{snippet.start}-{snippet.end})",
                "",
                "```python",
                snippet.text,
                "```",
                "",
            ]
        )
    if investigation.errors:
        lines.extend(["## Index errors", ""])
        lines.extend(f"- {error}" for error in investigation.errors)
        lines.append("")
    return "\n".join(lines)


def save_investigation(investigation: Investigation, workdir: Path) -> tuple[Path, Path]:
    """Write ``investigation.json`` and ``investigation.md`` into ``workdir``."""
    base = ensure_dir(Path(workdir))
    json_path = write_json(base / "investigation.json", investigation.to_dict())
    md_path = base / "investigation.md"
    md_path.write_text(investigation_markdown(investigation), encoding="utf-8")
    return json_path, md_path


def investigate(
    ticket: Ticket,
    repo_dir: Path,
    workdir: Path | None = None,
    *,
    journal: Journal | None = None,
) -> Investigation:
    """Run the investigation stage and optionally persist its artifacts."""
    investigation = investigation_from_ticket(ticket, repo_dir)
    if workdir is not None:
        json_path, md_path = save_investigation(investigation, workdir)
        if journal is not None:
            journal.log(
                "investigate",
                ticket_id=ticket.id,
                files=len(investigation.relevant_files),
                artifacts=[str(json_path), str(md_path)],
            )
    return investigation


def load_investigation_artifact(workdir: Path) -> Investigation:
    """Load a previously saved ``investigation.json``."""
    from ticketforge.common import read_json

    target = Path(workdir) / "investigation.json"
    if not target.exists():
        raise FileNotFoundError(f"missing artifact {target}: run the investigate stage first")
    data = read_json(target)
    return Investigation(
        ticket_id=str(data.get("ticket_id", "")),
        keywords=[str(item) for item in data.get("keywords", [])],
        relevant_files=[str(item) for item in data.get("relevant_files", [])],
        symbols=[SymbolRecord(**item) for item in data.get("symbols", [])],
        snippets=[Snippet(**item) for item in data.get("snippets", [])],
        summary=str(data.get("summary", "")),
        root=str(data.get("root", "")),
        errors=[str(item) for item in data.get("errors", [])],
        created_at=str(data.get("created_at", "")),
    )