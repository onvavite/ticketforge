#!/usr/bin/env python3
"""Render the TicketForge diagrams via the public mermaid.ink renderer.

Usage: python3 render.py [diagram-dir]
- Reads every ``*.mmd`` in the diagram directory.
- Fetches the SVG from ``https://mermaid.ink/svg/<base64url>`` and a JPEG from
  ``https://mermaid.ink/img/<base64url>`` (the ``/img`` endpoint returns JPEG).
- Strips the Font Awesome ``@import`` line from the SVG: the diagrams use no
  Font Awesome icons, so the import is dead weight, and GitHub strips external
  imports from SVGs rendered in ``<img>`` tags anyway.
- Prints the HTTP status and the byte size of every output, and exits non-zero
  when a render fails or returns a body that is not an SVG / not a JPEG.

This is documentation tooling only: it never imports or runs the ``ticketforge``
package and never touches the test suite. It makes exactly one kind of network
call, a GET to mermaid.ink -- no account, no key, no cost.
"""
from __future__ import annotations

import base64
import pathlib
import re
import subprocess
import sys
import time

INK_SVG = "https://mermaid.ink/svg/"
INK_IMG = "https://mermaid.ink/img/"
FA_IMPORT = re.compile(r'<style[^>]*>@import url\("https://cdnjs\.cloudflare\.com[^"]*"\);</style>\s*')
JPEG_MAGIC = b"\xff\xd8"


def fetch(url: str, tries: int = 3) -> tuple[int, bytes, str]:
    """GET via curl (urllib stalls on this host; curl works). Returns (status, body, ctype)."""
    last_err = ""
    for attempt in range(1, tries + 1):
        try:
            p = subprocess.run(
                ["curl", "-sS", "-w", "\n%{http_code}|%{content_type}",
                 "--max-time", "90", url],
                capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as e:
            last_err = f"curl timeout ({e})"
            time.sleep(5)
            continue
        if p.returncode != 0:
            last_err = p.stderr.decode("utf-8", "replace").strip()
            time.sleep(5)
            continue
        raw = p.stdout
        sep = raw.rfind(b"\n")
        meta_b = raw[sep + 1:].decode("ascii", "replace")
        body = raw[:sep]
        try:
            status_s, ctype = meta_b.split("|", 1)
            status = int(status_s)
        except ValueError:
            last_err = f"unparsable curl meta: {meta_b!r}"
            time.sleep(5)
            continue
        return status, body, ctype.strip()
    raise RuntimeError(f"fetch failed after {tries} tries: {url} — {last_err}")


def main(argv: list[str] | None = None) -> int:
    """Render every ``*.mmd`` of the directory; return 0 when all renders are clean."""
    argv = list(sys.argv[1:] if argv is None else argv)
    d = pathlib.Path(argv[0] if argv else ".")
    mmds = sorted(d.glob("*.mmd"))
    if not mmds:
        print(f"no .mmd file in {d.resolve()}")
        return 1
    ok = True
    for mmd in mmds:
        code = mmd.read_bytes()
        b64 = base64.urlsafe_b64encode(code).decode()
        # SVG
        status, data, ctype = fetch(INK_SVG + b64)
        svg = data.decode("utf-8", "replace")
        svg_clean, n = FA_IMPORT.subn("", svg)
        out_svg = mmd.with_suffix(".svg")
        out_svg.write_text(svg_clean, encoding="utf-8")
        print(f"{mmd.name} -> {out_svg.name}: HTTP {status} {ctype} "
              f"{len(data)} bytes in, {len(svg_clean.encode())} bytes out "
              f"(FA import stripped: {n})")
        if status != 200 or b"<svg" not in data:
            ok = False
        # JPEG (mermaid.ink /img returns image/jpeg)
        status, data, ctype = fetch(INK_IMG + b64)
        out_jpg = mmd.with_suffix(".jpg")
        out_jpg.write_bytes(data)
        print(f"{mmd.name} -> {out_jpg.name}: HTTP {status} {ctype} {len(data)} bytes")
        if status != 200 or not data.startswith(JPEG_MAGIC):
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())