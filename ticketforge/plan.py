"""Stage 3 -- plan: turn a ticket plus an investigation into a numbered plan.

The plan is a list of steps; every step carries the files it touches, a
description, acceptance criteria and -- for the purpose of this factory -- an
optional *declarative patch* that :mod:`ticketforge.implement` can apply
without any human decision::

    {"action": "create_file" | "append" | "replace",
     "path": "<relative to the repository root>",
     "content": "...", "old": "...", "new": "..."}

Patch synthesis is deliberately explicit and reviewable:

* **bug** tickets: every function that compares an ``item["id"]`` subscript
  directly against a raw parameter is repaired by coercing both sides to text
  (the classic "ids arrive as strings from a CLI or a query string" defect), the
  stale ``FIXME``/``TODO`` marker inside that function is dropped, and a comment
  records the reason.  Nothing else is rewritten.
* **feature** tickets: a new module is generated from a documented template.
* **docs** tickets: a Markdown section is appended to the project README.
* **chore** tickets: a changelog entry is appended.

Anything the planner cannot express declaratively is still described in the step
text, so a human (or a follow-up call) can finish the work.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from ticketforge.common import Journal, Ticket, ensure_dir, utc_now, write_json
from ticketforge.investigate import Investigation

# --------------------------------------------------------------------------- #
# Templates used by the declarative patches
# --------------------------------------------------------------------------- #
EXPORT_MODULE_TEMPLATE = '''"""JSON export helpers for the demo task manager (TicketForge ticket {ticket_id}).

The module turns the in-memory tasks of :mod:`todo` into a stable JSON document
so that another tool can consume them, or so that they can be archived.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:  # ``python -m demo_app`` from the project root
    from . import todo
except ImportError:  # direct script execution inside demo_app/
    import todo  # type: ignore[no-redef]


def export_to_json(path: str | Path | None = None) -> str:
    """Serialise every task as JSON and return the document.

    Args:
        path: Optional destination file.  When given, the document is also
            written there with a trailing newline.

    Returns:
        The JSON document, indented by two spaces.
    """
    document = json.dumps(todo.list(), indent=2, ensure_ascii=False)
    if path is not None:
        Path(path).write_text(document + "\\n", encoding="utf-8")
    return document


def export_count() -> int:
    """Return how many tasks a fresh export would contain."""
    return len(todo.list())


__all__ = ["export_count", "export_to_json"]
'''

CLI_DOCS_TEMPLATE = """## Command line

The demo application ships a small command line interface, `python -m demo_app`,
whose every command prints JSON on standard output:

| Command | Description |
| --- | --- |
| `add "title"` | Add a task and print the created task. |
| `list` | Print every task, in insertion order. |
| `complete <id>` | Mark a task as done; prints `{ "found": true }` when it worked. |
| `get <id>` | Print a single task, or `null` when the id is unknown. |
| `export [path]` | Write every task to a JSON file; omit the path for standard output. |
| `reset` | Forget every task (used by the test suite). |

Task ids are integers, and the commands also accept them as strings: the stored
value is compared as text, so `complete 1` and `complete "1"` behave identically.

Exit codes: `0` on success, `1` when a command fails (an unknown command or a
missing helper), `2` for a usage error reported by argparse.
"""

CHANGELOG_TEMPLATE = """## {date} -- {ticket_id} {title}

- {summary}
"""

FEATURE_STUB_TEMPLATE = '''"""Scaffold for {feature_name} (TicketForge ticket {ticket_id}).

The planner could not derive a full implementation from the ticket text, so this
module declares the public API the ticket asks for.  The behaviour still has to
be written; the acceptance criteria of the plan step describe what is missing.
"""

from __future__ import annotations

from typing import Any


def {function_name}(payload: Any) -> Any:
    """{summary}

    Raises:
        NotImplementedError: Always, until the behaviour is implemented.
    """
    raise NotImplementedError("{ticket_id}: {summary}")
'''

# --------------------------------------------------------------------------- #
# Value objects
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class Step:
    """One numbered step of an implementation plan."""

    id: str
    title: str
    files: list[str]
    description: str
    acceptance: list[str]
    patch: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "id": self.id,
            "title": self.title,
            "files": list(self.files),
            "description": self.description,
            "acceptance": list(self.acceptance),
            "patch": dict(self.patch) if self.patch else None,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Step:
        """Rebuild a step from its JSON representation."""
        if not isinstance(data, dict):
            raise ValueError("plan step must be a JSON object")
        return cls(
            id=str(data.get("id", "")),
            title=str(data.get("title", "")),
            files=[str(item) for item in data.get("files", [])],
            description=str(data.get("description", "")),
            acceptance=[str(item) for item in data.get("acceptance", [])],
            patch=dict(data["patch"]) if data.get("patch") else None,
        )

    @property
    def python_files(self) -> list[str]:
        """Return the ``.py`` files this step touches."""
        return [rel for rel in self.files if rel.endswith(".py")]


@dataclass(slots=True)
class Plan:
    """Stage 3 artifact: an ordered list of :class:`Step`."""

    ticket_id: str
    title: str
    kind: str
    steps: list[Step]
    summary: str
    created_at: str = ""
    repo: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "ticket_id": self.ticket_id,
            "title": self.title,
            "kind": self.kind,
            "created_at": self.created_at,
            "repo": self.repo,
            "step_count": len(self.steps),
            "summary": self.summary,
            "steps": [step.to_dict() for step in self.steps],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Plan:
        """Rebuild a plan from its JSON representation."""
        if not isinstance(data, dict):
            raise ValueError("plan payload must be a JSON object")
        return cls(
            ticket_id=str(data.get("ticket_id", "")),
            title=str(data.get("title", "")),
            kind=str(data.get("kind", "chore")),
            steps=[Step.from_dict(item) for item in data.get("steps", [])],
            summary=str(data.get("summary", "")),
            created_at=str(data.get("created_at", "")),
            repo=str(data.get("repo", "")),
        )

    @property
    def modules(self) -> list[str]:
        """Return the de-duplicated module names touched by the plan."""
        modules: list[str] = []
        for step in self.steps:
            for rel in step.python_files:
                module = rel[:-3].replace("/", ".")
                if module not in modules:
                    modules.append(module)
        return modules


# --------------------------------------------------------------------------- #
# Repair synthesis for bug tickets
# --------------------------------------------------------------------------- #
_ID_COMPARE_RE = re.compile(
    r"^(?P<indent>\s*)(?P<stmt>if\s+|elif\s+|while\s+)?"
    r"(?P<lhs>[A-Za-z_][\w.]*\[\s*[\"']id[\"']\s*\])\s*==\s*(?P<rhs>[A-Za-z_]\w*)\s*:\s*$"
)
_MARKER_RE = re.compile(r"^\s*#\s*(?:TODO|FIXME|XXX|HACK)\b")


@dataclass(slots=True)
class RepairSite:
    """A function whose id comparison has to be repaired."""

    file: str
    function: str
    lineno: int
    end_lineno: int
    original: str
    repaired: str
    markers_removed: int


def _function_params(node: ast.AST) -> set[str]:
    """Return the declared parameter names of a function-like node."""
    spec = node.args  # type: ignore[attr-defined]
    names = {arg.arg for arg in (*spec.posonlyargs, *spec.args, *spec.kwonlyargs)}
    if spec.vararg is not None:
        names.add(spec.vararg.arg)
    if spec.kwarg is not None:
        names.add(spec.kwarg.arg)
    return names


def find_repair_sites(repo_dir: Path, rel_files: Iterable[str]) -> list[RepairSite]:
    """Find the ``item["id"] == parameter`` comparisons in ``rel_files``.

    A site is a function whose body compares an ``"id"`` subscript directly
    against one of its own parameters.  That is the defect signature behind
    "my id does not work": the stored id is an integer, the caller usually
    passes the text read from a command line, an environment variable or a query
    string, and the strict ``==`` fails silently.
    """
    sites: list[RepairSite] = []
    for rel in rel_files:
        if not rel.endswith(".py"):
            continue
        path = Path(repo_dir) / rel
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:  # pragma: no cover - defensive
            continue
        try:
            tree = ast.parse(text, filename=str(path))
        except (SyntaxError, ValueError):  # pragma: no cover - defensive
            continue
        lines = text.splitlines()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            params = _function_params(node)
            matched = False
            for child in ast.walk(node):
                if not isinstance(child, ast.Compare) or len(child.ops) != 1:
                    continue
                if not isinstance(child.ops[0], ast.Eq):
                    continue
                left, right = child.left, child.comparators[0]
                if not (isinstance(left, ast.Subscript) and isinstance(left.slice, ast.Constant)):
                    continue
                if not isinstance(left.slice.value, str) or left.slice.value != "id":
                    continue
                for operand in (left, right):
                    if isinstance(operand, ast.Name) and operand.id in params:
                        matched = True
            if not matched:
                continue
            start = node.lineno
            end = getattr(node, "end_lineno", node.lineno)
            original = "\n".join(lines[start - 1 : end])
            sites.append(
                RepairSite(
                    file=rel,
                    function=node.name,
                    lineno=start,
                    end_lineno=end,
                    original=original,
                    repaired="",
                    markers_removed=0,
                )
            )
    return sites


def _repair_source(site: RepairSite, keywords: Sequence[str], ticket_id: str) -> None:
    """Fill ``site.repaired`` and ``site.markers_removed`` in place."""
    output: list[str] = []
    removed = 0
    for line in site.original.splitlines():
        if _MARKER_RE.match(line) and any(keyword in line.lower() for keyword in keywords):
            removed += 1
            continue
        match = _ID_COMPARE_RE.match(line)
        if not match:
            output.append(line)
            continue
        indent = match.group("indent")
        stmt = match.group("stmt") or ""
        comment = f"{indent}# ids may arrive as text or as numbers; compare them as text (ticket {ticket_id})"
        coerced = (
            f"{indent}{stmt}str({match.group('lhs')}) == str({match.group('rhs')}):"
        )
        output.append(comment)
        output.append(coerced)
    site.repaired = "\n".join(output)
    site.markers_removed = removed


# --------------------------------------------------------------------------- #
# Plan construction
# --------------------------------------------------------------------------- #
def _bug_steps(ticket: Ticket, investigation: Investigation, repo_dir: Path) -> list[Step]:
    """Build the steps of a bug ticket plan."""
    keywords = [keyword.lower() for keyword in investigation.keywords] or [ticket.kind]
    sites = find_repair_sites(repo_dir, investigation.relevant_files)[:6]
    steps: list[Step] = []
    for index, site in enumerate(sites, start=1):
        _repair_source(site, keywords, ticket.id)
        if site.repaired == site.original:  # pragma: no cover - defensive
            continue
        criteria = [
            f"`{site.function}()` accepts the task id as an integer or as a string",
            f"`{site.function}()` still reports an unknown id as not found",
            "the repaired comparison is covered by a generated regression test",
        ]
        if site.markers_removed:
            criteria.append("the stale FIXME/TODO marker inside the patched function is dropped")
        steps.append(
            Step(
                id=f"{index:02d}",
                title=f"Coerce ids before comparing them in `{site.function}()`",
                files=[site.file],
                description=(
                    f"`{site.file}`:{site.lineno}-{site.end_lineno} compares "
                    f'`task["id"]` with a raw parameter, so an id passed as a string '
                    '("1") never matches the stored integer (1). Both sides of the '
                    "comparison are now coerced to text and a comment records why."
                ),
                acceptance=criteria,
                patch={
                    "action": "replace",
                    "path": site.file,
                    "old": site.original,
                    "new": site.repaired,
                },
            )
        )
    if steps:
        return steps

    # No signature match: describe the manual work instead of inventing a patch.
    target = investigation.relevant_files[0] if investigation.relevant_files else "todo.py"
    return [
        Step(
            id="01",
            title=f"Reproduce and fix: {ticket.title}",
            files=[target],
            description=(
                "The investigation did not find an id comparison to repair "
                "automatically. The work has to be done manually, guided by the "
                "snippets of the investigation report."
            ),
            acceptance=[
                "the reported behaviour is reproduced by a failing test",
                "the test passes after the fix",
            ],
            patch=None,
        )
    ]


def _slug(name: str) -> str:
    """Return a snake_case version of ``name``."""
    return re.sub(r"_+", "_", re.sub(r"[^0-9a-zA-Z]+", "_", name.lower())).strip("_")


def _feature_steps(ticket: Ticket, investigation: Investigation, repo_dir: Path) -> list[Step]:
    """Build the steps of a feature ticket plan."""
    keywords = set(investigation.keywords or [])
    steps: list[Step] = []
    if "export" in keywords and ("json" in keywords or "tasks" in keywords or "tâches" in keywords):
        steps.append(
            Step(
                id="01",
                title="Add a JSON export helper to the demo application",
                files=["export.py"],
                description=(
                    "Create the export module next to `todo.py`. It serialises the "
                    "tasks as an indented JSON document, optionally writes it to a "
                    "file, and reports how many tasks an export contains."
                ),
                acceptance=[
                    "`export_to_json()` returns a valid JSON document",
                    "`export_to_json(path)` also writes the document to `path` with a trailing newline",
                    "`export_count()` returns the number of exported tasks",
                ],
                patch={
                    "action": "create_file",
                    "path": "export.py",
                    "content": EXPORT_MODULE_TEMPLATE.format(ticket_id=ticket.id),
                },
            )
        )
        steps.append(
            Step(
                id="02",
                title="Document the new export command in the demo README",
                files=["README.md"],
                description="Append the command line section describing the new helper.",
                acceptance=["the README documents the `export` command"],
                patch={"action": "append", "path": "README.md", "content": CLI_DOCS_TEMPLATE},
            )
        )
        return steps
    module = investigation.relevant_files[0] if investigation.relevant_files else "app.py"
    target_module = module if module.endswith(".py") else f"{module}.py"
    function = _slug(" ".join(sorted(keywords)[:3]) or ticket.slug()) or "feature"
    steps.append(
        Step(
            id="01",
            title="Declare the public API requested by the ticket",
            files=[target_module],
            description=(
                "The ticket did not match a known feature template, so the plan "
                "appends the requested API to the closest module found by the "
                "investigation. The behaviour still has to be written."
            ),
            acceptance=["the declared API matches the ticket wording"],
            patch={
                "action": "append",
                "path": target_module,
                "content": FEATURE_STUB_TEMPLATE.format(
                    ticket_id=ticket.id,
                    feature_name=ticket.title,
                    function_name=function[:64],
                    summary=ticket.body[:120],
                ),
            },
        )
    )
    return steps


def _docs_steps(ticket: Ticket, investigation: Investigation, repo_dir: Path) -> list[Step]:
    """Build the steps of a docs ticket plan."""
    target = "README.md"
    return [
        Step(
            id="01",
            title="Document the demo command line interface",
            files=[target],
            description=(
                "Append a command line section to the demo README: the available "
                "commands, the JSON output convention, the way task ids are "
                "compared and the exit codes of the CLI."
            ),
            acceptance=[
                "the section documents `add`, `list`, `complete`, `get`, `export` and `reset`",
                "the section explains that ids are accepted as text or as integers",
                "the section lists the exit codes",
            ],
            patch={"action": "append", "path": target, "content": CLI_DOCS_TEMPLATE},
        )
    ]


def _chore_steps(ticket: Ticket, investigation: Investigation, repo_dir: Path) -> list[Step]:
    """Build the steps of a chore ticket plan."""
    return [
        Step(
            id="01",
            title="Record the chore in the changelog",
            files=["CHANGELOG.md"],
            description="Append a dated changelog entry for the ticket.",
            acceptance=["the changelog entry mentions the ticket id and a one line summary"],
            patch={
                "action": "append",
                "path": "CHANGELOG.md",
                "content": CHANGELOG_TEMPLATE.format(
                    date=utc_now()[:10], ticket_id=ticket.id, title=ticket.title, summary=ticket.body[:120]
                ),
            },
        )
    ]


def build_plan(ticket: Ticket, investigation: Investigation, repo_dir: Path | None = None) -> Plan:
    """Build the implementation plan for ``ticket``.

    Args:
        ticket: The normalised ticket.
        investigation: The stage 2 result.
        repo_dir: Repository root the plan is written against; defaults to the
            root recorded in the investigation.

    Returns:
        A :class:`Plan`; nothing is written to disk here.
    """
    repo = Path(repo_dir) if repo_dir is not None else Path(investigation.root or ".")
    builders = {
        "bug": _bug_steps,
        "feature": _feature_steps,
        "docs": _docs_steps,
        "chore": _chore_steps,
    }
    steps = builders.get(ticket.kind, _chore_steps)(ticket, investigation, repo)
    summary = (
        f"{ticket.kind} ticket: {len(steps)} step(s) against {repo}; "
        f"files: {', '.join(sorted({rel for step in steps for rel in step.files})) or 'none'}"
    )
    return Plan(
        ticket_id=ticket.id,
        title=ticket.title,
        kind=ticket.kind,
        steps=steps,
        summary=summary,
        created_at=utc_now(),
        repo=str(repo),
    )


def plan_markdown(plan: Plan) -> str:
    """Render the plan as a Markdown document."""
    lines: list[str] = [
        f"# Implementation plan -- {plan.title}",
        "",
        f"- Ticket: `{plan.ticket_id}`",
        f"- Kind: `{plan.kind}`",
        f"- Repository: `{plan.repo}`",
        f"- Generated: {plan.created_at}",
        "",
        plan.summary,
        "",
    ]
    for step in plan.steps:
        lines.extend([f"## Step {step.id} -- {step.title}", "", step.description, "", "Files:"])
        lines.extend(f"- `{rel}`" for rel in step.files)
        lines.extend(["", "Acceptance criteria:"])
        lines.extend(f"- [ ] {criterion}" for criterion in step.acceptance)
        if step.patch:
            lines.extend(["", f"Declarative patch: `{step.patch.get('action')}` on `{step.patch.get('path')}`."])
        lines.append("")
    return "\n".join(lines)


def save_plan(plan: Plan, workdir: Path) -> tuple[Path, Path]:
    """Write ``plan.json`` and ``plan.md`` into ``workdir``."""
    base = ensure_dir(Path(workdir))
    json_path = write_json(base / "plan.json", plan.to_dict())
    md_path = base / "plan.md"
    md_path.write_text(plan_markdown(plan), encoding="utf-8")
    return json_path, md_path


def load_plan_artifact(workdir: Path) -> Plan:
    """Load a previously saved ``plan.json``."""
    from ticketforge.common import read_json

    target = Path(workdir) / "plan.json"
    if not target.exists():
        raise FileNotFoundError(f"missing artifact {target}: run the plan stage first")
    return Plan.from_dict(read_json(target))


def plan_ticket(
    ticket: Ticket,
    investigation: Investigation,
    repo_dir: Path | None = None,
    workdir: Path | None = None,
    *,
    journal: Journal | None = None,
) -> Plan:
    """Build the plan and optionally persist its artifacts."""
    plan = build_plan(ticket, investigation, repo_dir)
    if workdir is not None:
        json_path, md_path = save_plan(plan, workdir)
        if journal is not None:
            journal.log(
                "plan",
                ticket_id=ticket.id,
                steps=len(plan.steps),
                artifacts=[str(json_path), str(md_path)],
            )
    return plan