"""Endpoint detection: DOCKER_HOST, the active Docker context, then well-known sockets."""

import hashlib
import json
import os

import pytest

from debugpilot.docker import diagnostics
from debugpilot.docker.diagnostics import detect_endpoint, endpoint_description
from debugpilot.storage.config import Settings

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Unix socket detection")


@pytest.fixture
def home(tmp_path, monkeypatch):
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "XDG_RUNTIME_DIR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(diagnostics, "_platform_default", lambda: f"unix://{tmp_path}/none.sock")
    return tmp_path


def make_context(home, name, host):
    meta = home / ".docker" / "contexts" / "meta" / hashlib.sha256(name.encode()).hexdigest()
    meta.mkdir(parents=True)
    (meta / "meta.json").write_text(
        json.dumps({"Name": name, "Endpoints": {"docker": {"Host": host}}}), encoding="utf-8"
    )
    (home / ".docker" / "config.json").write_text(
        json.dumps({"currentContext": name}), encoding="utf-8"
    )


def make_socket(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return f"unix://{path}"


def test_docker_host_wins_over_everything(home, monkeypatch):
    make_context(home, "colima", "unix:///context.sock")
    make_socket(home / ".colima" / "default" / "docker.sock")
    monkeypatch.setenv("DOCKER_HOST", "unix:///from-env.sock")
    assert detect_endpoint() == ("unix:///from-env.sock", "DOCKER_HOST")


def test_active_context_is_used(home):
    make_context(home, "colima", f"unix://{home}/.colima/default/docker.sock")
    make_socket(home / ".docker" / "run" / "docker.sock")
    assert detect_endpoint() == (f"unix://{home}/.colima/default/docker.sock", "context colima")


def test_docker_context_env_overrides_the_config_file(home, monkeypatch):
    make_context(home, "colima", "unix:///colima.sock")
    make_context(home, "other", "unix:///other.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "other")
    assert detect_endpoint() == ("unix:///other.sock", "context other")


@pytest.mark.parametrize("host", ["ssh://me@server", "tcp://localhost:2375", "unix:////x"])
def test_remote_endpoints_from_env_or_context_are_ignored(home, monkeypatch, host):
    monkeypatch.setenv("DOCKER_HOST", host)
    make_context(home, "remote", host)
    assert detect_endpoint() == (diagnostics._platform_default(), "default")


def test_broken_context_files_fall_through(home):
    make_context(home, "colima", "unix:///colima.sock")
    meta = next((home / ".docker" / "contexts" / "meta").iterdir()) / "meta.json"
    meta.write_text("{not json", encoding="utf-8")
    assert detect_endpoint()[1] == "default"
    (home / ".docker" / "config.json").write_text('["currentContext"]', encoding="utf-8")
    assert detect_endpoint()[1] == "default"


def test_default_context_name_is_not_looked_up(home):
    make_context(home, "default", "unix:///should-not-be-used.sock")
    assert detect_endpoint()[1] == "default"


def test_known_socket_is_found_when_nothing_else_is_set(home):
    url = make_socket(home / ".colima" / "default" / "docker.sock")
    assert detect_endpoint() == (url, "Colima")


def test_existing_platform_default_beats_known_sockets(home, monkeypatch):
    url = make_socket(home / "standard.sock")
    monkeypatch.setattr(diagnostics, "_platform_default", lambda: url)
    make_socket(home / ".colima" / "default" / "docker.sock")
    assert detect_endpoint() == (url, "default")


def test_rootless_socket_uses_xdg_runtime_dir(home, monkeypatch):
    runtime = home / "run"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    url = make_socket(runtime / "docker.sock")
    assert detect_endpoint() == (url, "rootless Docker")


def test_nothing_found_falls_back_to_the_platform_default(home):
    assert detect_endpoint() == (diagnostics._platform_default(), "default")


def test_configured_endpoint_is_reported_as_config(home):
    settings = Settings(docker_endpoint="unix:///custom/docker.sock")
    assert endpoint_description(settings) == "Local Unix socket: docker.sock (config)"


def test_description_names_the_source_not_the_folder(home):
    make_socket(home / ".colima" / "default" / "docker.sock")
    assert endpoint_description(Settings()) == "Local Unix socket: docker.sock (Colima)"


def test_tilde_in_configured_endpoint_expands_to_home(home):
    settings = Settings(docker_endpoint="unix://~/.colima/default/docker.sock")
    assert settings.docker_endpoint == f"unix://{home}/.colima/default/docker.sock"
