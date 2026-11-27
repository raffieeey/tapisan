"""Installer guidance must match the shipped Codex profile layout."""

from __future__ import annotations

import shlex
from argparse import Namespace
from pathlib import Path

import pytest

from tapisan.cli import cmd_install


def test_codex_installer_points_to_the_profile_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    result = cmd_install(Namespace(target="codex", path=None, apply=True))
    output = capsys.readouterr().out

    assert result == 0
    assert "cp ~/.codex/tapisan/tapisan.config.toml ~/.codex/tapisan.config.toml" in output
    assert "codex -p tapisan" in output
    assert "~/.codex/config.toml" not in output
    assert (tmp_path / ".codex/tapisan/tapisan.config.toml").is_file()


def test_codex_installer_copies_the_profile_from_a_custom_path(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    custom = tmp_path / "my codex dir" / "tapisan"  # a space: the printed command must quote it

    result = cmd_install(Namespace(target="codex", path=str(custom), apply=True))
    output = capsys.readouterr().out

    assert result == 0
    assert (custom / "tapisan.config.toml").is_file()
    source = shlex.quote(str(custom / "tapisan.config.toml"))
    assert f"cp {source} ~/.codex/tapisan.config.toml" in output
    assert "~/.codex/tapisan/tapisan.config.toml" not in output
    assert not (tmp_path / "home" / ".codex").exists()  # nothing was written to the default location


def test_claude_installer_quotes_a_custom_path_with_spaces(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    destination = tmp_path / "claude plugins"

    result = cmd_install(Namespace(target="claude-code", path=str(destination), apply=True))
    output = capsys.readouterr().out
    command = next(line for line in output.splitlines() if line.startswith("Next: claude --plugin-dir "))

    assert result == 0
    assert (destination / "_vendor" / "tapisan").is_dir()
    assert command == f"Next: claude --plugin-dir {shlex.quote(str(destination))}"
    assert shlex.split(command) == ["Next:", "claude", "--plugin-dir", str(destination)]


@pytest.mark.parametrize("codex_exists", [False, True], ids=["missing-codex-dir", "existing-codex-dir"])
def test_codex_custom_path_instruction_creates_config_dir_before_copy(
    tmp_path, monkeypatch, capsys, codex_exists
):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    assert Path.home() == home
    codex_dir = home / ".codex"
    if codex_exists:
        codex_dir.mkdir()
    destination = tmp_path / "custom path"

    result = cmd_install(Namespace(target="codex", path=str(destination), apply=True))
    output = capsys.readouterr().out
    source = shlex.quote(str(destination / "tapisan.config.toml"))

    assert result == 0
    assert f"Next: mkdir -p ~/.codex && cp {source} ~/.codex/tapisan.config.toml" in output
    assert codex_dir.exists() is codex_exists
