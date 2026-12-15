"""The pinned "All logs" row above the Containers list."""

from rich.text import Text
from textual.binding import Binding
from textual.events import Click
from textual.message import Message
from textual.widgets import Static

from debugpilot.tui.container_list import group_style


class AllLogsRow(Static, can_focus=True):
    """Click, Enter or Space opens every running container's logs; Down returns to the list."""

    BINDINGS = [
        Binding("enter,space", "choose", "All logs", show=False),
        Binding("down", "leave", show=False),
    ]
    DEFAULT_CSS = """
    AllLogsRow { height: 1; padding: 0 1; color: $text-secondary; text-style: bold; }
    AllLogsRow:hover { background: $block-hover-background; }
    AllLogsRow.-active { background: $block-cursor-background; color: $block-cursor-foreground; }
    """

    class Chosen(Message):
        pass

    class Left(Message):
        pass

    def __init__(self, **kwargs):
        super().__init__("", markup=False, **kwargs)
        self._counts = (0, 0)

    def show_counts(self, running: int, total: int) -> None:
        if (running, total) != self._counts:
            self._counts = (running, total)
            self.refresh()

    @property
    def text(self) -> str:
        running, total = self._counts
        return f"≡ All logs {running}/{total}"

    def render(self) -> Text:
        running, total = self._counts
        label, count = "≡ All logs", f"{running}/{total}"
        gap = max(1, self.content_region.width - len(label) - len(count))
        return Text.assemble(label, " " * gap, (count, group_style(running, total)))

    def on_click(self, event: Click) -> None:
        event.stop()
        self.post_message(self.Chosen())

    def action_choose(self) -> None:
        self.post_message(self.Chosen())

    def action_leave(self) -> None:
        self.post_message(self.Left())
