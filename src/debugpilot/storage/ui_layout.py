"""UI layout preferences (panel heights and hidden All-logs projects), saved between sessions."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from debugpilot.core.exceptions import ConfigurationError
from debugpilot.storage.config import config_path

MAX_LAYOUT_BYTES = 65_536
MAX_ROWS = 500
MAX_HIDDEN_PROJECTS = 500
_ALLOWED_KEYS = frozenset(
    {
        "version",
        "host_terminal_rows",
        "code_profile_rows",
        "code_bottom_rows",
        "hidden_log_projects",
    }
)


@dataclass(frozen=True)
class LayoutState:
    """User-adjusted panel sizes and hidden projects remembered across restarts."""

    host_terminal_rows: int | None = None
    code_profile_rows: int | None = None
    code_bottom_rows: int | None = None
    hidden_log_projects: tuple[str, ...] = ()


def _parse_rows(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not (1 <= value <= MAX_ROWS):
        raise ValueError
    return value


def _parse_projects(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_HIDDEN_PROJECTS:
        raise ValueError
    if not all(isinstance(item, str) and bool(item) for item in value):
        raise ValueError
    return tuple(dict.fromkeys(value))


class LayoutStore:
    """Store UI layout beside the other settings; config.toml stays hand-edited."""

    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else config_path().parent / "layout.json"

    def load(self) -> LayoutState:
        """The saved layout state, or defaults when none was saved yet."""
        try:
            with self.path.open("rb") as stream:
                data = stream.read(MAX_LAYOUT_BYTES + 1)
        except FileNotFoundError:
            return LayoutState()
        except OSError:
            raise ConfigurationError(
                "Cannot read the saved layout; check the settings directory permissions."
            ) from None
        try:
            if len(data) > MAX_LAYOUT_BYTES:
                raise ValueError
            document = json.loads(data)
            if (
                not isinstance(document, dict)
                or not set(document).issubset(_ALLOWED_KEYS)
                or type(document.get("version")) is not int
                or document["version"] != 1
            ):
                raise ValueError
            return LayoutState(
                host_terminal_rows=_parse_rows(document.get("host_terminal_rows")),
                code_profile_rows=_parse_rows(document.get("code_profile_rows")),
                code_bottom_rows=_parse_rows(document.get("code_bottom_rows")),
                hidden_log_projects=_parse_projects(document.get("hidden_log_projects")),
            )
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise ConfigurationError(
                "Invalid saved layout; repair or delete layout.json. "
                "The existing file was not changed."
            ) from None

    def save(self, state: LayoutState) -> None:
        # Refuse to replace invalid/unreadable state; an absent file is a valid empty store.
        self.load()
        try:
            payload = {
                "version": 1,
                "host_terminal_rows": _parse_rows(state.host_terminal_rows),
                "code_profile_rows": _parse_rows(state.code_profile_rows),
                "code_bottom_rows": _parse_rows(state.code_bottom_rows),
                "hidden_log_projects": list(_parse_projects(list(state.hidden_log_projects))),
            }
            data = (json.dumps(payload, indent=2) + "\n").encode()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=self.path.parent, suffix=".tmp", delete=False
                ) as stream:
                    temporary = Path(stream.name)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        except ConfigurationError:
            raise
        except (OSError, ValueError, TypeError, RuntimeError):
            raise ConfigurationError(
                "Cannot save the layout; check the settings directory permissions. "
                "It stays in effect until Debugealo closes."
            ) from None

    def update(self, **changes: object) -> LayoutState:
        """Load current state, apply field updates, save atomically, and return it."""
        updated = replace(self.load(), **changes)
        self.save(updated)
        return updated
