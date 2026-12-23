"""The shell that T opens on the host, chosen in the app (Ctrl+P → Shell) and remembered.

Order: the choice made in the app, then host_shell in config.toml, then Auto, which is the
login shell named by $SHELL when it is supported and installed, else Bash.
"""

import json
import os
import shutil
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import get_args

from debugpilot.core.exceptions import ConfigurationError
from debugpilot.storage.config import HostShell, config_path

AUTO = "auto"
SHELLS: tuple[str, ...] = get_args(HostShell)
MAX_BYTES = 4096


def installed_shells(which: Callable[[str], str | None] | None = None) -> list[str]:
    if which is None:
        which = shutil.which
    return [shell for shell in SHELLS if which(shell)]


def login_shell(
    env: Mapping[str, str] | None = None, which: Callable[[str], str | None] | None = None
) -> str:
    """The shell $SHELL names when it is supported and installed, else bash."""
    if which is None:
        which = shutil.which
    value = (os.environ if env is None else env).get("SHELL") or ""
    name = PurePosixPath(value.replace("\\", "/")).name.lower().removesuffix(".exe")
    return name if name in SHELLS and which(name) else "bash"


def effective_shell(
    choice: str | None, configured: str | None, env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> str:
    selected = choice or configured or AUTO
    return login_shell(env, which) if selected == AUTO else selected


class ShellStore:
    """One choice ("auto" or a shell name) beside the other settings.

    config.toml stays hand-edited, as with the saved theme.
    """

    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else config_path().parent / "shell.json"

    def load(self) -> str | None:
        """The saved choice, or None when none was made yet."""
        try:
            with self.path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return None
        except OSError:
            raise ConfigurationError(
                "Cannot read the saved shell; check the settings directory permissions."
            ) from None
        try:
            if len(data) > MAX_BYTES:
                raise ValueError
            document = json.loads(data)
            if (not isinstance(document, dict) or set(document) != {"version", "shell"}
                    or type(document["version"]) is not int or document["version"] != 1
                    or document["shell"] not in (AUTO, *SHELLS)):
                raise ValueError
            return document["shell"]
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise ConfigurationError(
                "Invalid saved shell; repair or delete shell.json. "
                "The existing file was not changed."
            ) from None

    def save(self, choice: str) -> None:
        # Refuse to replace invalid state; an absent file is a valid empty store.
        self.load()
        if choice not in (AUTO, *SHELLS):
            raise ConfigurationError(f"Unknown shell: {choice}.")
        data = (json.dumps({"version": 1, "shell": choice}, indent=2) + "\n").encode()
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=self.path.parent, suffix=".tmp", delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except OSError:
            raise ConfigurationError(
                "Cannot save the shell; check the settings directory permissions. "
                "It stays in effect until debugealo closes."
            ) from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
