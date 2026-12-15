"""Search in Code's output: Ctrl+F finds text in the run terminal or the debug output."""

from __future__ import annotations

from rich.segment import Segment
from rich.style import Style
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.strip import Strip
from textual.widgets import Input, RichLog, Static

# A match stands out from both terminal colors and the cursor's reverse video.
MATCH_STYLE = Style(color="black", bgcolor="#facc15", bold=True)

Match = tuple[int, int, int]


def find_matches(lines: list[str], query: str) -> list[Match]:
    """Every occurrence of ``query`` as (line, start, end), ignoring case."""
    if not query:
        return []
    needle = query.casefold()
    matches: list[Match] = []
    for index, line in enumerate(lines):
        haystack = line.casefold()
        start = haystack.find(needle)
        while start != -1:
            matches.append((index, start, start + len(needle)))
            start = haystack.find(needle, start + len(needle))
    return matches


def mark(strip: Strip, start: int, end: int) -> Strip:
    """The strip with the cells from ``start`` to ``end`` drawn as a match."""
    start, end = max(0, start), min(strip.cell_length, end)
    if start >= end:
        return strip
    middle = Strip(Segment.apply_style(strip.crop(start, end), post_style=MATCH_STYLE))
    return Strip.join([strip.crop(0, start), middle, strip.crop(end)])


class SearchableLog(RichLog):
    """A RichLog whose lines can be searched, scrolled to and marked."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._match: Match | None = None

    def search_lines(self) -> list[str]:
        return [strip.text for strip in self.lines]

    def show_match(self, match: Match | None) -> None:
        self._match = match
        if match is not None:
            self.auto_scroll = False
            self.scroll_to(y=max(0, match[0] - self.size.height // 2), animate=False)
        else:
            self.auto_scroll = True
            self.scroll_end(animate=False)
        self.refresh()

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        match = self._match
        if match is None or match[0] != y + round(self.scroll_offset.y):
            return strip
        left = round(self.scroll_offset.x)
        return mark(strip, match[1] - left, match[2] - left)


class SearchInput(Input):
    """Enter or Up goes to an older match, Down to a newer one, Esc closes."""

    BINDINGS = [
        Binding("enter,up", "step(-1)", "Older match", show=False),
        Binding("down", "step(1)", "Newer match", show=False),
        Binding("escape", "close", "Close search", show=False),
    ]

    class Step(Message):
        def __init__(self, direction: int):
            super().__init__()
            self.direction = direction

    class Close(Message):
        pass

    def action_step(self, direction: int) -> None:
        self.post_message(self.Step(direction))

    def action_close(self) -> None:
        self.post_message(self.Close())


class OutputSearch(Horizontal):
    """The search bar above Code's output; it says which match is shown."""

    DEFAULT_CSS = """
    OutputSearch { height: 1; background: $surface; }
    OutputSearch #code-search-input { width: 1fr; height: 1; border: none; padding: 0 1; }
    OutputSearch #code-search-status { width: auto; height: 1; padding: 0 1; color: $text-muted; }
    """

    def compose(self):
        yield SearchInput(placeholder="Search output · Enter/↑ older · ↓ newer · Esc close",
                          id="code-search-input")
        yield Static("", id="code-search-status", markup=False)

    def show_status(self, text: str) -> None:
        self.query_one("#code-search-status", Static).update(text)
