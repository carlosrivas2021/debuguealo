"""Ctrl+P → Shell: pick the shell that T opens on the host."""

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from debugpilot.storage.host_shell import AUTO


class ShellPicker(ModalScreen[str | None]):
    """Dismisses with "auto" or a shell name, or None when closed with Escape."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Close")]
    DEFAULT_CSS = """
    ShellPicker { align: center middle; }
    ShellPicker #shell-picker {
        width: 44; max-width: 100%; height: auto; max-height: 90%;
        border: round $accent; background: $surface; padding: 0 1;
    }
    ShellPicker #shell-picker-title { text-style: bold; height: 1; }
    ShellPicker #shell-picker-hint { color: $text-muted; height: 1; }
    ShellPicker OptionList { height: auto; max-height: 14; border: none; padding: 0; }
    """

    def __init__(self, current: str, login: str, installed: list[str]):
        super().__init__()
        self._current = current
        self._login = login
        self._installed = installed

    def compose(self) -> ComposeResult:
        def label(text: str, key: str) -> str:
            return f"{'●' if key == self._current else ' '} {text}"

        options = [Option(label(f"Auto ({self._login}, your login shell)", AUTO), id=AUTO)]
        options += [Option(label(shell, shell), id=shell) for shell in self._installed]
        with Vertical(id="shell-picker"):
            yield Static("Shell for T", id="shell-picker-title")
            yield OptionList(*options)
            yield Static("Enter chooses · Esc closes · next T uses it", id="shell-picker-hint")

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        ids = [AUTO, *self._installed]
        options.highlighted = ids.index(self._current) if self._current in ids else 0
        options.focus()

    @on(OptionList.OptionSelected)
    def _chosen(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)
