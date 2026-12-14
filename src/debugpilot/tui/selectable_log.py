"""A RichLog whose text can be selected with the mouse and that wraps to its own width."""

from collections.abc import Callable

from rich.segment import Segment, Segments
from rich.style import Style
from rich.text import Text
from textual.color import Color
from textual.events import Resize
from textual.scrollbar import ScrollBarRender
from textual.selection import Selection
from textual.strip import Strip
from textual.widgets import RichLog

THIN_BAR = "\u2584"


class ThinBarRender(ScrollBarRender):
    """A horizontal scrollbar half a row tall: a lower-half block per cell.

    A scrollbar cannot be less than one row, so it is drawn as a thin line in the lower half of
    its row instead. Partly filled cells at the ends of the thumb are drawn as thumb.
    """

    page_background = Color(0, 0, 0)

    def __rich_console__(self, console, options):
        background = self.page_background.rich_color
        for bar in super().__rich_console__(console, options):
            thin = []
            for segment in bar.segments:
                style = segment.style
                if segment.control or style is None:
                    thin.append(segment)
                    continue
                blank = not segment.text.strip("\u00a0 ")
                # The thumb is drawn reversed; its ends are partly filled cells of the bar color
                color = style.color if style.reverse or not blank else style.bgcolor
                thin.append(Segment(THIN_BAR * len(segment.text),
                                    Style(color=color, bgcolor=background, meta=style.meta)))
            yield Segments(thin, new_lines=False)


class SelectableRichLog(RichLog):
    """Textual's RichLog neither selects text nor wraps to the pane: it wraps at the console
    width (80 columns), however wide the pane is. This one selects like Textual's Log does, and
    wraps to the pane width, again when the pane is resized. With `wrap` off a line keeps its
    full width and the log scrolls sideways, so ASCII art stays whole. With `auto_scroll` off new
    lines no longer pull the view to the end.

    A wrapped line is stored as several rows, so a selection copies each row on its own line.
    """

    def __init__(self, source: Callable[[], list[Text]], **kwargs):
        super().__init__(**kwargs)
        # Where the lines come from, so they can be wrapped again at a new width
        self._source = source
        self._wrapped_at = 0
        self.horizontal_scrollbar.renderer = self._thin_bar

    def _thin_bar(self, **kwargs) -> ScrollBarRender:
        # Made on every draw, so the line follows the theme's background
        renderer = type("ThinBar", (ThinBarRender,), {
            "page_background": self.background_colors[0]})
        return renderer(**kwargs)

    def write(self, content, width=None, expand=False, shrink=True, scroll_end=None,
              animate=False):
        if width is None and self._size_known:
            width = self.scrollable_content_region.width or None
            if width and not self.wrap and isinstance(content, Text):
                # Rich measures no wider than the console (80), which would cut a long line
                width = max(width, content.cell_len)
        return super().write(content, width, expand, shrink, scroll_end, animate)

    def redraw(self) -> None:
        # While following, the log ends at the newest line; otherwise the view stays where the
        # user was reading, since clearing would send it back to the top
        offset = self.scroll_offset
        self.clear()
        for line in self._source():
            self.write(line)
        if not self.auto_scroll:
            self.call_after_refresh(self.scroll_to, offset.x, offset.y, animate=False)

    def on_resize(self, event: Resize) -> None:
        super().on_resize(event)
        width = self.scrollable_content_region.width
        if self._size_known and width and width != self._wrapped_at:
            rewrap = bool(self._wrapped_at)
            self._wrapped_at = width
            if rewrap:
                self.redraw()

    def get_selection(self, selection: Selection) -> tuple[str, str] | None:
        text = "\n".join(strip.text.rstrip() for strip in self.lines)
        return selection.extract(text), "\n"

    def selection_updated(self, selection: Selection | None) -> None:
        self._line_cache.clear()
        self.refresh()

    def _render_line(self, y: int, scroll_x: int, width: int) -> Strip:
        selection = self.text_selection
        if selection is None or y >= len(self.lines):
            strip = super()._render_line(y, scroll_x, width)
            # Offsets tell Textual which text a mouse position is over
            return strip.apply_offsets(scroll_x, y) if y < len(self.lines) else strip
        line = self.lines[y]
        span = selection.get_span(y)
        if span is not None:
            start, end = span
            if end == -1:
                end = line.cell_length
            highlight = self.screen.get_component_rich_style("screen--selection")
            line = Strip.join([
                line.crop(0, start), line.crop(start, end).apply_style(highlight),
                line.crop(end),
            ])
        line = line.crop_extend(scroll_x, scroll_x + width, self.rich_style)
        return line.apply_offsets(scroll_x, y)
