#!/usr/bin/env python3
"""test_help.py - the built-in help and the docs keep up with the options."""

import re
from pathlib import Path

import pytest

import op

DOCS = Path(__file__).parent / "docs"


def output(capsys, *args):
    with pytest.raises(SystemExit) as e:
        op.main(list(args))
    assert e.value.code == 0
    return capsys.readouterr().out


def commands(text):
    """Arguments of every example command in a text."""
    found = re.findall(r"^\s*(?:python|uv run) op\.py (.+)$", text, re.MULTILINE)
    assert found
    return [line.split("#")[0].split() for line in found]


def long_options(capsys):
    usage = output(capsys, "--help")
    found = set(re.findall(r"^  (?:-\w, )?(--[\w-]+)", usage, re.MULTILINE))
    assert {"--move", "--audit-redirect", "--removed-list"} <= found
    return found - {"--help", "--examples", "--version"}


def test_every_example_is_a_valid_command(capsys):
    texts = [
        output(capsys, "--examples"),
        (DOCS / "usage-examples.md").read_text(encoding="utf-8"),
        (DOCS / "removed-photos.md").read_text(encoding="utf-8"),
        (DOCS / "image-matching.md").read_text(encoding="utf-8"),
    ]
    for text in texts:
        for args in commands(text):
            parsed = op.parse_arguments(args)
            one = parsed.cache_only or parsed.similar_report or parsed.audit_redirect
            assert (parsed.destination_dir is None) == bool(one), args


def test_every_option_has_an_example(capsys):
    shown = output(capsys, "--examples")
    short = {
        "--move": "-m", "--copy": "-c", "--extensions": "-j", "--verbose": "-v",
        "--exifOnly": "-x", "--dryrun": "-d", "--duplicate-handling": "-D",
        "--no-comprehensive-check": "-N", "--redirect-dir": "-R",
        "--duplicate-keyword": "-K", "--cache-dir": "-C", "--benchmark": "-B",
        "--cache-only": "-O",
    }  # fmt: skip
    used = {word for args in commands(shown) for word in args}
    missing = [o for o in long_options(capsys) if short.get(o, o) not in used]
    assert not missing


def test_every_option_is_in_the_usage_page(capsys):
    page = (DOCS / "usage.md").read_text(encoding="utf-8")
    assert not [o for o in long_options(capsys) if f"`{o}" not in page]


def test_help_is_readable_in_any_console(capsys):
    """Characters outside ASCII turn into question marks when redirected."""
    assert output(capsys, "--help").isascii()
    assert output(capsys, "--examples").isascii()
