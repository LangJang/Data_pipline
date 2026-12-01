"""Smoke tests: the CLI routes every command and every command has a parser."""

import io
from contextlib import redirect_stdout

from scs_pipeline import cli
from scs_pipeline.settings import get_settings


def test_top_level_help_lists_every_command():
    buffer = io.StringIO()
    try:
        with redirect_stdout(buffer):
            cli.main(["--help"])
    except SystemExit as exc:
        assert exc.code == 0
    text = buffer.getvalue()
    for command in cli.COMMANDS:
        assert command in text


def test_unknown_command_returns_2():
    with redirect_stdout(io.StringIO()):
        assert cli.main(["definitely-not-a-command"]) == 2


def test_no_command_returns_2():
    with redirect_stdout(io.StringIO()):
        assert cli.main([]) == 2


def test_every_command_exposes_help():
    for command in cli.COMMANDS:
        buffer = io.StringIO()
        try:
            with redirect_stdout(buffer):
                cli.main([command, "--help"])
        except SystemExit as exc:
            assert exc.code == 0, f"{command} --help exited {exc.code}"
        assert buffer.getvalue(), f"{command} --help printed nothing"


def test_settings_are_loaded_for_real_commands():
    settings = get_settings()
    assert settings.root.is_dir()
    assert (settings.root / "pyproject.toml").is_file()
