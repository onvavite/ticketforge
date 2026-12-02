"""Deterministic change engine — the three supported change classes.

Each change is a pure text transformation anchored on code patterns that
must be present in the target file; after applying it the file is compiled
with ``py_compile`` so a broken edit is never reported as success.
"""

from __future__ import annotations

import py_compile
import re
from pathlib import Path

from .common import TicketForgeError, UsageError


def _ensure_import(source: str, module: str) -> str:
    if re.search(rf"^import {re.escape(module)}\b", source, re.MULTILINE):
        return source
    lines = source.splitlines()
    insert_at = 0
    for i, line in enumerate(lines):
        if line.startswith(("import ", "from ")):
            insert_at = i + 1
    lines.insert(insert_at, f"import {module}")
    return "\n".join(lines) + "\n"


def _compile_ok(path: Path) -> None:
    try:
        py_compile.compile(str(path), doraise=True)
    except py_compile.PyCompileError as exc:
        raise TicketForgeError(f"change produced invalid Python in {path}: {exc}")


def add_cli_flag(source: str, *, command: str, flag: str, data_loader: str | None,
                 help_text: str = "Output as JSON") -> str:
    """Add ``--<flag>`` to the ``<command>`` argparse sub-parser + handler branch."""
    flag_name = flag.lstrip("-")
    dest = flag_name.replace("-", "_")
    # 1. find the sub-parser creation:  <var> = subparsers.add_parser("<command>"...)
    m = re.search(
        rf"^(\s*)(\w+)\s*=\s*subparsers\.add_parser\(\s*['\"]{re.escape(command)}['\"]",
        source, re.MULTILINE,
    )
    if not m:
        raise UsageError(
            f"add-cli-flag: no sub-parser for command '{command}' found "
            f"(expected `subparsers.add_parser(\"{command}\")`)"
        )
    var = m.group(2)
    if re.search(rf"{re.escape(var)}\.add_argument\(\s*['\"]--{re.escape(flag_name)}['\"]", source):
        raise TicketForgeError(f"add-cli-flag: --{flag_name} is already present on '{command}'")
    arg_line = (f'{m.group(1)}{var}.add_argument("--{flag_name}", action="store_true", '
                f'help="{help_text}")')
    # insert right after the add_parser(...) statement (it may span lines)
    depth = 0
    i = source.index("(", m.start())
    while True:
        ch = source[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    insert_pos = source.index("\n", i) + 1
    source = source[:insert_pos] + arg_line + "\n" + source[insert_pos:]

    # 2. branch the handler: `if args.command == "<command>":` (or elif)
    hm = re.search(rf"^(\s*)(?:if|elif)\s+args\.command\s*==\s*['\"]{re.escape(command)}['\"]\s*:", source, re.MULTILINE)
    if not hm:
        raise UsageError(f"add-cli-flag: no handler branch for command '{command}' found")
    indent = hm.group(1) + "    "
    loader = data_loader or "load_entries"
    branch = (
        f'{indent}if getattr(args, "{dest}", False):\n'
        f"{indent}    print(json.dumps({loader}(), indent=2))\n"
        f"{indent}    return 0\n"
    )
    pos = source.index("\n", hm.start()) + 1
    source = source[:pos] + branch + source[pos:]
    return _ensure_import(source, "json")


def add_function(source: str, *, function_name: str, function_body: str | None,
                 call_site: str | None = None) -> str:
    """Append a function definition to the file (body from ticket or generated)."""
    if re.search(rf"^def {re.escape(function_name)}\s*\(", source, re.MULTILINE):
        raise TicketForgeError(f"add-function: function '{function_name}' already exists")
    if function_body:
        body = function_body.rstrip("\n") + "\n"
        if not body.startswith("def "):
            body = f"def {function_name}():\n" + "\n".join(
                ("    " + line if line.strip() else line) for line in body.splitlines()
            ) + "\n"
    else:
        body = (
            f"def {function_name}():\n"
            f'    """Added by TicketForge."""\n'
            f"    return None\n"
        )
    source = source.rstrip("\n") + "\n\n\n" + body
    if call_site:
        m = re.search(rf"^(.*{re.escape(call_site)}.*)$", source, re.MULTILINE)
        if not m:
            raise UsageError(f"add-function: call_site pattern not found: {call_site!r}")
        indent = re.match(r"^(\s*)", m.group(1)).group(1)
        source = source[: m.end()] + f"\n{indent}{function_name}()" + source[m.end():]
    return source


def add_validation(source: str, *, function_name: str, validation_code: str) -> str:
    """Insert a validation guard at the top of ``function_name``'s body."""
    m = re.search(rf"^def {re.escape(function_name)}\b.*?:\s*\n", source, re.MULTILINE)
    if not m:
        raise UsageError(f"add-validation: function '{function_name}' not found")
    guard = validation_code.rstrip("\n")
    if not guard:
        raise UsageError("add-validation: ticket is missing 'validation_code'")
    # skip a docstring if present
    pos = m.end()
    rest = source[pos:]
    dm = re.match(r"(\s*(?:\"\"\"|''').*?(?:\"\"\"|''')\s*\n)", rest, re.DOTALL)
    if dm:
        pos += dm.end()
    indented = "\n".join("    " + line if line.strip() else line for line in guard.splitlines())
    source = source[:pos] + indented + "\n" + source[pos:]
    return source


def apply_change(ticket: dict, target_dir: Path) -> dict:
    """Apply the ticket's change to the target repo. Returns a change record."""
    change_type = str(ticket.get("change_type", "")).strip()
    if change_type not in ("add-function", "add-cli-flag", "add-validation"):
        raise UsageError(
            f"implement: unsupported change_type {change_type!r} "
            f"(supported: add-function, add-cli-flag, add-validation)"
        )
    rel = str(ticket.get("target_file", "")).strip()
    if not rel:
        raise UsageError("implement: ticket is missing 'target_file'")
    path = target_dir / rel
    if not path.is_file():
        raise UsageError(f"implement: target file not found: {path}")
    before = path.read_text(encoding="utf-8")
    if change_type == "add-cli-flag":
        after = add_cli_flag(
            before,
            command=str(ticket.get("command", "")),
            flag=str(ticket.get("flag", "--json")),
            data_loader=str(ticket.get("data_loader")) if ticket.get("data_loader") else None,
            help_text=str(ticket.get("flag_help", "Output as JSON")),
        )
    elif change_type == "add-function":
        after = add_function(
            before,
            function_name=str(ticket.get("function_name", "")),
            function_body=str(ticket.get("function_body")) if ticket.get("function_body") else None,
            call_site=str(ticket.get("call_site")) if ticket.get("call_site") else None,
        )
    else:
        after = add_validation(
            before,
            function_name=str(ticket.get("function_name", "")),
            validation_code=str(ticket.get("validation_code", "")),
        )
    if after == before:
        raise TicketForgeError("implement: change produced no modification")
    path.write_text(after, encoding="utf-8")
    _compile_ok(path)
    return {"change_type": change_type, "file": rel, "before": before, "after": after}
