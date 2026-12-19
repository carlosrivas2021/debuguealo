"""`shell = "zsh"` in config.toml opens zsh with the user's startup files instead of Bash."""

import os
from pathlib import Path

import pytest
from test_code_shell import choose, shell_app
from test_terminal_environment import adapters, inherited  # noqa: F401
from test_tui_central_terminal import central_app
from test_tui_grouping import until
from textual.widgets import DataTable

from debugpilot.core.exceptions import ConfigurationError
from debugpilot.storage.config import Settings, load_settings
from debugpilot.terminal import session as backend
from debugpilot.terminal.session import TerminalSession, TerminalUnavailable


@pytest.mark.parametrize("shell", ["bash", "zsh", "/bin/zsh", "/usr/local/bin/bash"])
def test_bash_or_zsh_is_accepted(tmp_path, shell):
    config = tmp_path / "config.toml"
    config.write_text(f'shell = "{shell}"\n')
    assert load_settings(config).shell == shell


@pytest.mark.parametrize("shell", ["fish", "/bin/sh", "", "zsh -l"])
def test_other_shells_are_a_configuration_error(tmp_path, shell):
    config = tmp_path / "config.toml"
    config.write_text(f'shell = "{shell}"\n')
    with pytest.raises(ConfigurationError):
        load_settings(config)


@pytest.mark.asyncio
async def test_zsh_runs_the_users_startup_files_and_reports_the_folder(
    adapters, inherited, tmp_path  # noqa: F811
):
    control, calls, temp_root = adapters
    control["windows"] = False
    session = TerminalSession(lambda text: None)
    try:
        await session.open_host(tmp_path, shell="zsh")
        _kind, argv, kwargs = calls[0]
        assert argv[-2:] == [str(tmp_path / "zsh"), "-i"]
        env = kwargs["env"]
        # zsh reads its startup files from a private folder that hands over to the user's.
        private = Path(env["ZDOTDIR"])
        assert private.parent == temp_root and env["DEBUGEALO_ZDOTDIR"] == str(private)
        assert env["DEBUGEALO_USER_ZDOTDIR"] == os.environ.get("ZDOTDIR", "")
        assert "$ZDOTDIR/.zshenv" in (private / ".zshenv").read_text()
        rc = (private / ".zshrc").read_text()
        assert "$ZDOTDIR/.zshrc" in rc and "add-zsh-hook precmd" in rc and "]7;file://" in rc
        # Everything else is the user's own environment, without Bash's prompt hook.
        extra = {"ZDOTDIR", "DEBUGEALO_ZDOTDIR", "DEBUGEALO_USER_ZDOTDIR"}
        assert {k: v for k, v in env.items() if k not in extra} == dict(os.environ)
    finally:
        await session.close_session()
    # The private folder goes away with the session.
    assert list(temp_root.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("shell", "login_shell"), [
    (None, "/bin/bash"), (None, None), (None, "/usr/bin/fish"), ("bash", "/bin/zsh"),
])
async def test_bash_stays_the_isolated_default(
    adapters, inherited, monkeypatch, tmp_path, shell, login_shell  # noqa: F811
):
    # Bash when $SHELL is bash, unset or another shell, and whenever config.toml says bash.
    control, calls, _temp_root = adapters
    control["windows"] = False
    if login_shell is None:
        monkeypatch.delenv("SHELL", raising=False)
    else:
        monkeypatch.setenv("SHELL", login_shell)
    session = TerminalSession(lambda text: None)
    try:
        await session.open_host(tmp_path, shell=shell)
        _kind, argv, kwargs = calls[0]
        assert argv[-4:] == [str(tmp_path / "bash"), "--noprofile", "--norc", "-i"]
        assert "ZDOTDIR" not in kwargs["env"] or "ZDOTDIR" in os.environ
    finally:
        await session.close_session()


@pytest.mark.asyncio
async def test_a_missing_configured_shell_says_where_to_change_it(
    adapters, monkeypatch, tmp_path  # noqa: F811
):
    monkeypatch.setattr(backend.shutil, "which", lambda name: None)
    session = TerminalSession(lambda text: None)
    with pytest.raises(TerminalUnavailable, match="zsh was not found on PATH.*config.toml"):
        await session.open_host(tmp_path, shell="zsh")


@pytest.mark.asyncio
async def test_t_in_containers_opens_the_configured_shell(tmp_path, monkeypatch):
    app, _docker, made, *_ = central_app(tmp_path, monkeypatch)
    app.engine.settings = Settings(shell="zsh")
    async with app.run_test(size=(120, 40)) as pilot:
        table = app.query_one("#launch-profiles", DataTable)
        await until(pilot, lambda: table.row_count > 0)
        table.focus()
        await pilot.press("t")
        await until(pilot, lambda: made and hasattr(made[-1], "host"))
        assert made[-1].shell == "zsh"


@pytest.mark.asyncio
async def test_t_in_code_opens_the_configured_shell(monkeypatch, tmp_path):
    app, _roots, made = shell_app(monkeypatch, tmp_path)
    app.engine.settings = Settings(shell="zsh")
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.click("#area-code")
        await choose(pilot, app, 0)
        await pilot.press("t")
        await until(pilot, lambda: made and hasattr(made[-1], "host"))
        assert made[-1].shell == "zsh"


@pytest.mark.asyncio
async def test_without_a_configured_shell_the_login_shell_zsh_is_used(
    adapters, inherited, monkeypatch, tmp_path  # noqa: F811
):
    control, calls, _temp_root = adapters
    control["windows"] = False
    monkeypatch.setenv("SHELL", "/usr/local/bin/zsh")
    session = TerminalSession(lambda text: None)
    try:
        await session.open_host(tmp_path)
        _kind, argv, kwargs = calls[0]
        assert argv[-2:] == ["/usr/local/bin/zsh", "-i"]
        assert "DEBUGEALO_ZDOTDIR" in kwargs["env"]
    finally:
        await session.close_session()


@pytest.mark.asyncio
async def test_a_login_shell_that_is_gone_falls_back_to_bash(
    adapters, inherited, monkeypatch, tmp_path  # noqa: F811
):
    control, calls, _temp_root = adapters
    control["windows"] = False
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setattr(
        backend.shutil, "which", lambda name: None if "zsh" in name else str(tmp_path / name)
    )
    session = TerminalSession(lambda text: None)
    try:
        await session.open_host(tmp_path)
        _kind, argv, _kwargs = calls[0]
        assert argv[-4:] == [str(tmp_path / "bash"), "--noprofile", "--norc", "-i"]
    finally:
        await session.close_session()


def test_windows_keeps_bash_whatever_shell_says(adapters, monkeypatch):  # noqa: F811
    control, _calls, _temp_root = adapters
    control["windows"] = True
    monkeypatch.setenv("SHELL", "/bin/zsh")
    assert backend._host_argv(None)[0].endswith("bash.exe")
