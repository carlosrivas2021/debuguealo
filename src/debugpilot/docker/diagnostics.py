import asyncio
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from debugpilot.core.models import CheckStatus, DiagnosticCheck
from debugpilot.storage.config import Settings

MAX_CONTEXT_FILE_BYTES = 64 * 1024


def _platform_default() -> str:
    if os.name == "nt":
        return "npipe:////./pipe/docker_engine"
    return "unix:///var/run/docker.sock"


def _local(endpoint: str | None) -> str | None:
    """The endpoint when the shared Settings rule accepts it, so remote ones are never used."""
    if not endpoint:
        return None
    try:
        return Settings(docker_endpoint=endpoint).docker_endpoint
    except ValidationError:
        return None


def _context_endpoint() -> tuple[str, str] | None:
    """Host of the active Docker CLI context, reading only its name and endpoint address."""
    name = os.environ.get("DOCKER_CONTEXT")
    try:
        config_dir = Path(os.environ.get("DOCKER_CONFIG") or Path.home() / ".docker")
        if not name:
            with (config_dir / "config.json").open("rb") as stream:
                name = json.loads(stream.read(MAX_CONTEXT_FILE_BYTES)).get("currentContext")
        if not isinstance(name, str) or not name or name == "default":
            return None
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
        with (config_dir / "contexts" / "meta" / digest / "meta.json").open("rb") as stream:
            host = json.loads(stream.read(MAX_CONTEXT_FILE_BYTES))["Endpoints"]["docker"]["Host"]
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return None
    endpoint = _local(host) if isinstance(host, str) else None
    return (endpoint, f"context {name}") if endpoint else None


# Where each tool puts its Docker socket. Checked only when it exists.
def _known_sockets() -> list[tuple[str, Path]]:
    try:
        home = Path.home()
    except RuntimeError:
        return []
    sockets = [
        ("Colima", home / ".colima" / "default" / "docker.sock"),
        ("Docker Desktop", home / ".docker" / "run" / "docker.sock"),
    ]
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        sockets.append(("rootless Docker", Path(runtime) / "docker.sock"))
    return sockets


def detect_endpoint() -> tuple[str, str]:
    """The local Engine endpoint and where it came from, when no setting names one.

    Order: DOCKER_HOST, the active Docker context, the platform default socket when it
    exists (so an existing setup never changes), well-known tool sockets, then the
    platform default. Only local sockets and pipes are accepted.
    """
    endpoint = _local(os.environ.get("DOCKER_HOST"))
    if endpoint:
        return endpoint, "DOCKER_HOST"
    if found := _context_endpoint():
        return found
    default = _platform_default()
    if os.name != "nt":
        if Path(default.removeprefix("unix://")).exists():
            return default, "default"
        for tool, socket in _known_sockets():
            if socket.exists() and (endpoint := _local(f"unix://{socket}")):
                return endpoint, tool
    return default, "default"


def default_endpoint() -> str:
    return detect_endpoint()[0]


class DockerDiagnostics:
    """Read-only SDK probe with a private environment and cancelable process."""

    def __init__(self, settings: Settings):
        self._endpoint = settings.docker_endpoint or default_endpoint()
        self._timeout = settings.docker_timeout_seconds

    async def inspect(self) -> list[DiagnosticCheck]:
        process = None
        try:
            with tempfile.TemporaryDirectory(prefix="debugpilot-probe-") as directory:
                # SDK construction always reads Docker config. Use an existing
                # private empty config, never the user's registry credentials.
                (Path(directory) / "config.json").write_text("{}", encoding="utf-8")
                environment = {
                    key: value
                    for key, value in os.environ.items()
                    if key.upper() in {"SYSTEMROOT", "WINDIR"}
                }
                environment.update(DOCKER_CONFIG=directory, PYTHONUTF8="1")
                try:
                    async with asyncio.timeout(self._timeout * 2 + 3):
                        process = await asyncio.create_subprocess_exec(
                            sys.executable,
                            "-m",
                            "debugpilot.docker.probe",
                            self._endpoint,
                            str(self._timeout),
                            env=environment,
                            cwd=directory,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.DEVNULL,
                            limit=4096,
                            **({"creationflags": 0x08000000} if os.name == "nt" else {}),
                        )
                        assert process.stdout is not None
                        data = bytearray()
                        while chunk := await process.stdout.read(4097 - len(data)):
                            data.extend(chunk)
                            if len(data) > 4096:
                                raise ValueError("Oversized diagnostic response")
                        await process.wait()
                        if process.returncode != 0:
                            raise ValueError("Diagnostic worker failed")
                        return TypeAdapter(list[DiagnosticCheck]).validate_python(json.loads(data))
                finally:
                    if process is not None:
                        if process.returncode is None:
                            try:
                                process.kill()
                            except ProcessLookupError:
                                pass
                        await process.wait()
        except (OSError, TimeoutError, ValueError, ValidationError):
            return [
                DiagnosticCheck(
                    name="Docker",
                    status=CheckStatus.ERROR,
                    detail="Local diagnostic worker failed or timed out. Check Docker setup.",
                ),
                DiagnosticCheck(
                    name="Permissions", status=CheckStatus.UNKNOWN, detail="Not established"
                ),
                DiagnosticCheck(
                    name="Docker server", status=CheckStatus.UNKNOWN, detail="Unavailable"
                ),
            ]


def endpoint_description(settings: Settings) -> str:
    endpoint, source = (
        (settings.docker_endpoint, "config") if settings.docker_endpoint else detect_endpoint()
    )
    if endpoint.startswith("unix://"):
        return f"Local Unix socket: {Path(endpoint.removeprefix('unix://')).name} ({source})"
    return f"Local Windows named pipe ({source})"
