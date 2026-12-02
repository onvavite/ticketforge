"""Smoke tests: package imports and CLI entry point exist."""

from ticketforge import __version__


def test_version_defined():
    assert __version__


def test_cli_importable():
    import ticketforge.cli  # noqa: F401
