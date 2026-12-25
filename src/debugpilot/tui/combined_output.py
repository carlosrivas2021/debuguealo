"""Every Code run and debug output in one stream, each line tagged with its profile."""

import re
from collections import deque
from collections.abc import Callable
from datetime import datetime

from rich.text import Text

MAX_LINES = 2000
# Same per-line cap as container logs (docs/docker.md); a longer line is cut into pieces.
MAX_LINE_CHARS = 16_384

# Cursor moves, screen clears, titles and charset switches mean nothing in a plain list of
# lines. Colors (SGR, final byte "m") are kept.
_NON_TEXT = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-ln-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[()][ -~]"
    r"|\x1b[=>78cDEHM]"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]"
)
# ANSI names, so each terminal theme picks colors that suit it.
PALETTE = (
    "cyan", "magenta", "yellow", "green",
    "bright_blue", "bright_red", "bright_cyan", "bright_magenta",
)


class CombinedOutput:
    """Splits raw program output into lines, each led by its arrival time and profile badge.

    The badge is a filled block, so it cannot be mistaken for a color the program prints.
    The time is when this view received the line, not the program's own clock.

    shortcut: bounded by line count only, so 2000 maximal lines can hold about 32 MB; add a
    byte budget like LogBuffer's if that ever matters. A color set on one line does not carry
    over to the next, and a progress bar rewritten with a carriage return shows its last state.
    """

    def __init__(
        self,
        on_line: Callable[[Text], None] | None = None,
        max_lines: int = MAX_LINES,
        clock: Callable[[], datetime] = datetime.now,
        on_profiles: Callable[[tuple[str, ...]], None] | None = None,
    ):
        # The clock is a parameter so tests can pin the time
        self._clock = clock
        # Whether lines lead with their arrival time; turning it off hides it for lines
        # already received too, because the time is kept apart from the rest of the line
        self.timestamps = True
        # Only lines containing this text (ignoring case) are shown, as they are shown; empty
        # shows every line. The lines themselves are all kept.
        self.query = ""
        # Profiles hidden from the view; their lines are still retained so showing restores them.
        self.hidden_profiles: set[str] = set()
        self._entries: deque[tuple[str, str, Text]] = deque(maxlen=max_lines)
        self._on_line = on_line
        self._on_profiles = on_profiles
        self._pending: dict[str, str] = {}
        self._colors: dict[str, str] = {}
        self._profiles: list[str] = []

    @property
    def profiles(self) -> tuple[str, ...]:
        """Profiles that have produced output, in arrival order."""
        return tuple(self._profiles)

    def profile_color(self, profile: str) -> str:
        return self._colors.get(profile, PALETTE[0])

    @property
    def lines(self) -> list[Text]:
        shown = (
            self._render(stamp, rest)
            for profile, stamp, rest in self._entries
            if profile not in self.hidden_profiles
        )
        return [line for line in shown if self._matches(line)]

    def _matches(self, line: Text) -> bool:
        return self.query.casefold() in line.plain.casefold()

    def plain_text(self) -> str:
        """Every line shown, without colors."""
        return "\n".join(line.plain for line in self.lines)

    def _render(self, stamp: str, rest: Text) -> Text:
        if not self.timestamps:
            return rest
        line = Text()
        line.append(f"{stamp} ", style="dim")
        line.append_text(rest)
        return line

    def write(self, profile: str, text: str) -> None:
        """Add program output; a line appears once its newline arrives."""
        pending = self._pending.get(profile, "") + text
        *complete, pending = pending.split("\n")
        for line in complete:
            self._emit(profile, line)
        while len(pending) > MAX_LINE_CHARS:
            self._emit(profile, pending[:MAX_LINE_CHARS])
            pending = pending[MAX_LINE_CHARS:]
        self._pending[profile] = pending

    def write_line(self, profile: str, line: str) -> None:
        self.write(profile, line.rstrip("\r\n") + "\n")

    def flush(self, profile: str) -> None:
        """Show a last line that never got its newline, such as a prompt."""
        pending = self._pending.pop(profile, "")
        if pending:
            self._emit(profile, pending)

    def mark(self, profile: str, message: str) -> None:
        """A status line, such as a run starting or ending, after any unfinished output."""
        self.flush(profile)
        self._add(profile, Text(f"── {message} ──", style="dim"))

    def _emit(self, profile: str, raw: str) -> None:
        # A carriage return rewrites the line, so only what follows the last one remains.
        visible = _NON_TEXT.sub("", raw.rstrip("\r").rsplit("\r", 1)[-1])
        self._add(profile, Text.from_ansi(visible))

    def _add(self, profile: str, body: Text) -> None:
        is_new = profile not in self._colors
        color = self._colors.setdefault(profile, PALETTE[len(self._colors) % len(PALETTE)])
        if is_new:
            self._profiles.append(profile)
            if self._on_profiles is not None:
                self._on_profiles(tuple(self._profiles))
        rest = Text()
        rest.append(f"[{profile}]", style=f"bold black on {color}")
        rest.append(" ")
        rest.append_text(body)
        stamp = self._clock().strftime("%H:%M:%S.%f")[:-3]
        self._entries.append((profile, stamp, rest))
        if self._on_line is not None and profile not in self.hidden_profiles:
            line = self._render(stamp, rest)
            if self._matches(line):
                self._on_line(line)
