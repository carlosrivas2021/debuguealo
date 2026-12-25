"""Full-width host Bash docked under the dashboard, apart from the Compose output card."""

from collections.abc import Callable

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static

from debugpilot.tui.pane_splitter import PaneSplitter
from debugpilot.tui.terminal_view import TerminalPane

# The shell always keeps rows to type in, and the panel above keeps rows of its own.
MIN_SHELL_ROWS = 4
MIN_ROWS_ABOVE = 6


class HostTerminal(Vertical):
    def __init__(
        self,
        *,
        escape_hook=None,
        exit_hook=None,
        cwd_hook=None,
        host_shell="bash",
        initial_rows: int | None = None,
        on_resized: Callable[[int], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._initial_rows = initial_rows
        self._on_resized = on_resized
        self.terminal_pane = TerminalPane(
            id="terminal-pane", escape_hook=escape_hook, exit_hook=exit_hook,
            cwd_hook=cwd_hook, host_shell=host_shell,
        )

    def on_mount(self) -> None:
        if self._initial_rows is not None:
            self.terminal_pane.styles.height = max(MIN_SHELL_ROWS, self._initial_rows)

    def compose(self) -> ComposeResult:
        # Drag it up or down, or press Alt+Up / Alt+Down, to give the shell more rows.
        yield PaneSplitter(id="host-terminal-splitter")
        with Horizontal(id="host-terminal-controls"):
            yield Static(
                "Terminal inactive · C container shell · T host Bash",
                id="terminal-context",
                markup=False,
            )
        yield self.terminal_pane

    @on(PaneSplitter.Moved, "#host-terminal-splitter")
    def _splitter_moved(self, event: PaneSplitter.Moved) -> None:
        event.stop()
        # Dragging up moves the boundary up, which gives the shell rows.
        self.resize(-event.rows)

    def resize(self, rows: int) -> None:
        """Give the shell ``rows`` more rows (fewer when negative), within bounds."""
        pane = self.terminal_pane
        if self.has_class("minimized") or not pane.region or self.parent is None:
            return
        current = pane.size.height
        chrome = self.size.height - current
        limit = self.parent.size.height - MIN_ROWS_ABOVE - chrome
        new_height = max(MIN_SHELL_ROWS, min(current + rows, limit))
        pane.styles.height = new_height
        if self._on_resized is not None:
            self._on_resized(new_height)

    def set_terminal_status(self, status: str) -> None:
        self.query_one("#terminal-context", Static).update(status)
