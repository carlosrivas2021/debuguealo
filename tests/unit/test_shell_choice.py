"""Ctrl+P → Shell: auto-detect the login shell, list the installed ones, remember the pick."""

import json
import os

import pytest
from test_tui_grouping import Docker, until
from textual.widgets import OptionList

from debugpilot.core.engine import DebugPilotEngine
from debugpilot.core.exceptions import ConfigurationError
from debugpilot.storage.config import Settings
from debugpilot.storage.host_shell import (
    MAX_BYTES,
    ShellStore,
    effective_shell,
    installed_shells,
    login_shell,
)
from debugpilot.tui.app import DebugPilotApp
from debugpilot.tui.code_workspace import CodeWorkspace
from debugpilot.tui.shell_picker import ShellPicker


def found(*names):
    return lambda name: f"/x/{name}" if name in names else None


@pytest.mark.parametrize(
    "env, expected",
    [
        ({"SHELL": "/bin/zsh"}, "zsh"),
        ({"SHELL": "/usr/bin/fish"}, "fish"),
        ({"SHELL": "C:\\Program Files\\Git\\usr\\bin\\bash.exe"}, "bash"),
        ({"SHELL": "/usr/bin/pwsh"}, "pwsh"),
        ({"SHELL": "/bin/tcsh"}, "bash"),  # not a supported shell
        ({"SHELL": ""}, "bash"),
        ({}, "bash"),
    ],
)
def test_login_shell_comes_from_shell_when_supported(env, expected):
    assert login_shell(env, found("bash", "zsh", "fish", "pwsh", "sh")) == expected


def test_login_shell_falls_back_to_bash_when_it_is_not_installed():
    assert login_shell({"SHELL": "/bin/zsh"}, found("bash")) == "bash"


def test_only_installed_shells_are_listed_in_a_fixed_order():
    assert installed_shells(found("fish", "bash", "zsh")) == ["bash", "zsh", "fish"]


@pytest.mark.parametrize(
    "choice, configured, expected",
    [
        ("fish", "zsh", "fish"),  # the app's choice wins over config.toml
        (None, "zsh", "zsh"),
        (None, None, "zsh"),  # Auto: the login shell
        ("auto", "fish", "zsh"),  # Auto chosen in the app also overrides config.toml
    ],
)
def test_choice_then_config_then_auto(choice, configured, expected):
    env = {"SHELL": "/bin/zsh"}
    assert effective_shell(choice, configured, env, found("zsh", "bash")) == expected


def test_store_round_trip_and_absent_file(tmp_path):
    store = ShellStore(tmp_path / "shell.json")
    assert store.load() is None
    store.save("zsh")
    assert store.load() == "zsh"
    assert json.loads(store.path.read_text(encoding="utf-8")) == {"version": 1, "shell": "zsh"}
    store.save("auto")
    assert store.load() == "auto"
    assert [p.name for p in tmp_path.iterdir()] == ["shell.json"]  # no leftover temp file


@pytest.mark.parametrize(
    "content",
    [
        "{", "[]", '{"version": 1}', '{"version": 2, "shell": "zsh"}',
        '{"version": 1, "shell": "powershell"}', '{"version": 1, "shell": "zsh", "x": 1}',
        '{"version": true, "shell": "zsh"}', "x" * (MAX_BYTES + 1),
    ],
)
def test_invalid_files_are_reported_and_never_overwritten(tmp_path, content):
    store = ShellStore(tmp_path / "shell.json")
    store.path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Invalid saved shell"):
        store.load()
    with pytest.raises(ConfigurationError):
        store.save("zsh")
    assert store.path.read_text(encoding="utf-8") == content


def test_an_unknown_shell_is_refused(tmp_path):
    with pytest.raises(ConfigurationError, match="Unknown shell"):
        ShellStore(tmp_path / "shell.json").save("/bin/rm")


def make_app(tmp_path):
    return DebugPilotApp(DebugPilotEngine(Settings(), docker=Docker()), workspace=tmp_path)


async def test_the_picker_lists_auto_first_marks_the_current_and_returns_the_choice():
    from textual.app import App

    results = []

    class Host(App):
        def on_mount(self):
            self.push_screen(ShellPicker("zsh", "zsh", ["bash", "zsh", "fish"]), results.append)

    app = Host()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        options = app.screen.query_one(OptionList)
        labels = [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]
        assert labels == ["  Auto (zsh, your login shell)", "  bash", "● zsh", "  fish"]
        assert options.highlighted == 2
        await pilot.press("down", "enter")
        await pilot.pause()
    assert results == ["fish"]


async def test_escape_closes_the_picker_without_a_choice():
    from textual.app import App

    results = []

    class Host(App):
        def on_mount(self):
            self.push_screen(ShellPicker("auto", "bash", ["bash"]), results.append)

    app = Host()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
    assert results == [None]


async def test_the_palette_offers_shell_and_choosing_applies_to_every_terminal(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SHELL", "/bin/zsh")
    app = make_app(tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        titles = [command.title for command in app.get_system_commands(app.screen)]
        assert "Shell" in titles
        workspace = app.query_one(CodeWorkspace)
        app._shell_chosen("sh")
        await pilot.pause()
        assert app._host_terminal_pane.host_shell == "sh"
        assert workspace._host_shell == "sh"
        assert ShellStore().load() == "sh"
        app._shell_chosen(None)  # closing the list changes nothing
        assert ShellStore().load() == "sh"


async def test_the_saved_choice_is_used_at_startup(tmp_path):
    ShellStore().save("sh")
    app = make_app(tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app._host_terminal_pane.host_shell == "sh"
        assert app.query_one(CodeWorkspace)._host_shell == "sh"


async def test_without_a_choice_the_login_shell_is_used(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("zsh is not on PATH on Windows")
    monkeypatch.setattr("debugpilot.storage.host_shell.shutil.which", found("zsh", "bash"))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    app = make_app(tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app._host_terminal_pane.host_shell == "zsh"


async def test_a_broken_shell_file_is_reported_and_the_default_is_used(tmp_path, monkeypatch):
    monkeypatch.setenv("SHELL", "")
    ShellStore().path.parent.mkdir(parents=True, exist_ok=True)
    ShellStore().path.write_text("{", encoding="utf-8")
    app = make_app(tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: any(
            "Invalid saved shell" in n.message for n in app._notifications))
        assert app._host_shell() == "bash"
