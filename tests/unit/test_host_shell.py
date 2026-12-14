"""The host shell opened by T follows the `host_shell` setting."""

import os
import shutil
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from debugpilot.storage.config import Settings
from debugpilot.terminal import TerminalSession, TerminalUnavailable
from debugpilot.terminal import session as session_module
from debugpilot.tui.terminal_view import TerminalPane


def test_the_setting_is_optional_and_unknown_shells_are_rejected():
    assert Settings().host_shell is None  # Auto
    assert Settings(host_shell="zsh").host_shell == "zsh"
    with pytest.raises(ValidationError):
        Settings(host_shell="powershell")
    with pytest.raises(ValidationError):
        Settings(host_shell="/bin/zsh; rm -rf /")


def test_bash_launch_is_unchanged(monkeypatch):
    monkeypatch.setattr(session_module, "_host_argv", lambda: ["bash", "--noprofile"])
    argv, env, scratch = session_module._host_launch("bash")
    assert argv == ["bash", "--noprofile"] and scratch is None
    assert "__debugealo" not in env.get("PROMPT_COMMAND", "") and "printf" in env["PROMPT_COMMAND"]


@pytest.mark.parametrize(
    "shell, expected",
    [("sh", ["/x/sh", "-i"]), ("pwsh", ["/x/pwsh", "-NoLogo"])],
)
def test_shells_without_a_folder_report_open_plainly(monkeypatch, shell, expected):
    monkeypatch.setattr(shutil, "which", lambda name: f"/x/{name}")
    argv, _env, scratch = session_module._host_launch(shell)
    assert argv == expected and scratch is None


def test_fish_reports_its_folder_after_the_user_config(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: f"/x/{name}")
    argv, _env, scratch = session_module._host_launch("fish")
    assert argv[:3] == ["/x/fish", "-i", "--init-command"] and scratch is None
    assert "--on-event fish_prompt" in argv[3] and "]7;file://" in argv[3]


def test_zsh_runs_the_users_files_then_reports_its_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda name: f"/x/{name}")
    monkeypatch.setenv("ZDOTDIR", str(tmp_path / "mine"))
    argv, env, scratch = session_module._host_launch("zsh")
    try:
        folder = Path(scratch.name)
        assert argv == ["/x/zsh", "-i"]
        assert env["ZDOTDIR"] == scratch.name == env["DEBUGEALO_ZDOTDIR"]
        assert env["DEBUGEALO_USER_ZDOTDIR"] == str(tmp_path / "mine")
        assert "source" in (folder / ".zshenv").read_text(encoding="utf-8")
        zshrc = (folder / ".zshrc").read_text(encoding="utf-8")
        assert zshrc.index('source "$ZDOTDIR/.zshrc"') < zshrc.index("precmd_functions")
        assert "]7;file://" in zshrc
    finally:
        scratch.cleanup()


def test_zsh_without_zdotdir_falls_back_to_home(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: f"/x/{name}")
    monkeypatch.delenv("ZDOTDIR", raising=False)
    monkeypatch.delenv("DEBUGEALO_USER_ZDOTDIR", raising=False)
    _argv, env, scratch = session_module._host_launch("zsh")
    try:
        assert "DEBUGEALO_USER_ZDOTDIR" not in env
        assert "${DEBUGEALO_USER_ZDOTDIR:-$HOME}" in (
            Path(scratch.name) / ".zshenv").read_text(encoding="utf-8")
    finally:
        scratch.cleanup()


def test_missing_shell_names_it_and_the_setting(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(TerminalUnavailable, match=r"fish was not found.*host_shell"):
        session_module._host_launch("fish")


async def test_zsh_startup_folder_is_removed_when_the_directory_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda name: f"/x/{name}")
    made = []
    real = session_module._host_launch

    def spy(shell):
        result = real(shell)
        made.append(Path(result[2].name))
        return result

    monkeypatch.setattr(session_module, "_host_launch", spy)
    session = TerminalSession(lambda _text: None)
    session.host_shell = "zsh"
    with pytest.raises(TerminalUnavailable, match="working directory"):
        await session.open_host(tmp_path / "missing")
    assert made and not made[0].exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX pseudo-terminal")
async def test_zsh_startup_folder_lives_with_the_session(monkeypatch, tmp_path):
    # A Python interpreter stands in for zsh: only the folder's lifetime is under test.
    monkeypatch.setattr(shutil, "which", lambda name: sys.executable)
    seen = []
    real = session_module._host_launch

    def spy(shell):
        result = real(shell)
        seen.append(Path(result[2].name))
        return result

    monkeypatch.setattr(session_module, "_host_launch", spy)
    session = TerminalSession(lambda _text: None)
    session.host_shell = "zsh"
    await session.open_host(tmp_path)
    try:
        assert seen[0].is_dir() and (seen[0] / ".zshrc").is_file()
    finally:
        await session.close_session()
    assert not seen[0].exists()


def test_pane_hands_its_shell_to_every_session():
    pane = TerminalPane(host_shell="fish")
    assert pane._make_session(on_output=lambda _text: None).host_shell == "fish"
    assert TerminalPane()._make_session(on_output=lambda _text: None).host_shell == "bash"


def _prompt_output(prompt_command: str, ps1: str, script: str = "") -> str:
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    result = subprocess.run(
        [bash, "--noprofile", "--norc", "-i"],
        input=f"{script}exit\n", capture_output=True, text=True, timeout=20,
        env={**os.environ, "PS1": ps1, "PROMPT_COMMAND": prompt_command},
    )
    return result.stdout + result.stderr


def test_a_prompt_calling_git_ps1_does_not_fail_without_the_profile_files():
    ps1 = "start `__git_ps1` end\\n$ "
    assert "command not found" in _prompt_output("", ps1)  # the failure being fixed
    output = _prompt_output(session_module._host_environment()["PROMPT_COMMAND"], ps1)
    assert "command not found" not in output and "start  end" in output


def test_an_existing_git_ps1_is_not_replaced():
    ps1 = "start `__git_ps1` end\\n$ "
    output = _prompt_output(
        session_module._host_environment()["PROMPT_COMMAND"], ps1,
        script="__git_ps1() { printf REAL; }\n",
    )
    assert "start REAL end" in output


def test_the_stub_leaves_a_prompt_without_git_ps1_alone():
    env = session_module._host_environment()["PROMPT_COMMAND"]
    output = _prompt_output(env, "plain\\n$ ", script="declare -F __git_ps1; echo rc=$?\n")
    assert "rc=1" in output  # no stand-in was defined
