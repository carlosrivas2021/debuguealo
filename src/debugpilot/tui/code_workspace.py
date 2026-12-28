"""Central code profiles and one independently owned local execution."""

import asyncio
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.message import Message
from textual.widgets import Button, DataTable, Input, Static

from debugpilot.core.exceptions import ConfigurationError
from debugpilot.storage.code_projects import CodeProjectStore
from debugpilot.storage.git_branches import (
    GitError,
    local_branches,
    repository_root,
    switch_branch,
)
from debugpilot.storage.git_head import current_branch
from debugpilot.storage.ui_layout import LayoutState, LayoutStore
from debugpilot.terminal.session import TerminalUnavailable
from debugpilot.tui.branch_picker import BranchPicker
from debugpilot.tui.code_debug import CodeDebug
from debugpilot.tui.code_terminal import CodeTerminal
from debugpilot.tui.combined_output import MAX_LINES, CombinedOutput
from debugpilot.tui.list_filter import ListFilter, matches
from debugpilot.tui.output_search import OutputSearch, SearchInput, find_matches
from debugpilot.tui.pane_splitter import PaneSplitter
from debugpilot.tui.project_finder import FILES, TEXT, ProjectFinder
from debugpilot.tui.selectable_log import SelectableRichLog
from debugpilot.tui.source_browser import SourceBrowser, SourceText
from debugpilot.tui.terminal_view import TerminalPane
from debugpilot.tui.theme import theme_style

# Left to right on screen; Ctrl+Left/Right (or Alt+Left/Right) move between them.
# The debug panel's tables join while a debug session shows it; its text fields are left
# out, since they keep Ctrl/Alt+arrows for moving in the text.
PANES = (
    "#code-projects", "#source-tree", "#source-breakpoints-title", "#source-breakpoints",
    "#source-text",
    "#code-stack", "#code-watches", "#code-variables",
)
# The profile list keeps room for six profiles until resized; the file tree keeps four rows.
DEFAULT_PROFILE_ROWS = 6
MIN_PROFILE_ROWS = 2
MIN_TREE_ROWS = 4


class ProfileToggle(Static, can_focus=True):
    """A profile in All output: a click, Enter or Space shows or hides its lines."""

    BINDINGS = [
        Binding("enter,space", "toggle", "Show/hide profile", show=False),
    ]

    class Toggled(Message):
        def __init__(self, toggle: "ProfileToggle"):
            super().__init__()
            self.toggle = toggle

        @property
        def control(self) -> "ProfileToggle":
            return self.toggle

    def __init__(self, profile: str, *, color: str, shown: bool):
        super().__init__()
        self.profile = profile
        self._color = color
        self.shown = shown

    def render(self) -> Text:
        if self.shown:
            return Text(f"● {self.profile}", style=f"bold {self._color}")
        return Text(f"○ {self.profile}", style="dim strike")

    def action_toggle(self) -> None:
        self.shown = not self.shown
        self.refresh()
        self.post_message(self.Toggled(self))

    def on_click(self) -> None:
        self.action_toggle()


class BranchLabel(Static):
    """The selected profile's branch; clicking it opens the list of local branches."""

    class Clicked(Message):
        pass

    def on_click(self, event) -> None:
        event.stop()
        self.post_message(self.Clicked())


# A profile row's icon: running, debugging, or none when stopped.
STATUS_ICONS = {"run": ("▶", "text-success"), "debug": ("◉", "text-warning")}
# Sessions report state only for the selected profile; this also catches the others.
STATUS_REFRESH_SECONDS = 0.5


def _display_path(path: Path) -> str:
    """A folder as a shell shows it: under the home folder, starting with ~."""
    try:
        relative = path.relative_to(Path.home())
    except (ValueError, RuntimeError):
        return str(path)
    return "~" if relative == Path(".") else f"~/{relative.as_posix()}"


class CodeWorkspace(Vertical):
    # Shown in the footer only while focus is inside Code; the app-level F9 stays hidden.
    BINDINGS = [
        Binding("f9", "app.toggle_breakpoint", "Breakpoint"),
        Binding("shift+f9", "app.edit_breakpoint", "Condition"),
        # Same key as the host terminal in Containers; text fields still type an "o".
        Binding("o", "app.toggle_code_terminal", "Output"),
        Binding("a", "toggle_all_output", "All output"),
        # Same key as stopping a container in Containers.
        Binding("s", "stop_run", "Stop"),
        # Same key as Recreate in Containers, which Code disables. A live profile
        # restarts like VS Code's Restart; otherwise R rereads launch.json.
        Binding("r", "restart_run", "Restart"),
        Binding("r", "reload_profiles", "Reload"),
        # Go to the live program's input: Program input while debugging, else its terminal.
        Binding("p", "focus_prompt", "Prompt"),
        # The debug console, shown under the debug output while paused.
        Binding("colon", "focus_console", "Evaluate"),
        # Where the debugger pauses on exceptions: uncaught, all, or none.
        Binding("e", "cycle_exceptions", "Exceptions"),
        # The profile's Git branches, like clicking the branch in the action bar.
        Binding("b", "switch_branch", "Branch"),
        # A shell at the root of the project in the file tree; T again goes back.
        Binding("t", "toggle_shell", "Shell"),
        Binding("T,shift+t", "close_shell", "Close shell"),
        # A line by its text, or (Shift+F) a file by its name, in the project in the tree.
        Binding("f", "find_text", "Find text"),
        Binding("F,shift+f", "find_file", "Find file"),
        Binding("slash", "filter_profiles", "Filter"),
        # Text in the run or debug output; the shell keeps Ctrl+F for its own programs.
        Binding("ctrl+f", "search_output", "Search output"),
        Binding("escape", "clear_profiles_filter", show=False),
        # Move the boundary between profiles and files, like dragging the splitter.
        Binding("alt+up", "resize_profiles(-1)", show=False),
        Binding("alt+down", "resize_profiles(1)", show=False),
        # Priority: the read-only source would otherwise use them for word jumps.
        Binding("ctrl+left", "focus_pane(-1)", "Pane ←", priority=True),
        Binding("ctrl+right", "focus_pane(1)", "Pane →", priority=True),
        # macOS takes Ctrl+arrows for switching spaces; Option+arrows do the same here.
        Binding("alt+left", "focus_pane(-1)", show=False, priority=True),
        Binding("alt+right", "focus_pane(1)", show=False, priority=True),
    ]

    def __init__(self, host_shell="bash", layout_store: LayoutStore | None = None):
        super().__init__(id="code-workspace")
        self.store = CodeProjectStore()
        self._host_shell = host_shell
        self._layout_store = layout_store if layout_store is not None else LayoutStore()
        try:
            saved_layout = self._layout_store.load()
        except ConfigurationError:
            saved_layout = LayoutState()
        self._saved_bottom_rows = saved_layout.code_bottom_rows
        self._profiles = {}
        self._shutting_down = False
        self._restarting = False
        self._profile_rows = (
            max(MIN_PROFILE_ROWS, saved_layout.code_profile_rows)
            if saved_layout.code_profile_rows is not None
            else DEFAULT_PROFILE_ROWS
        )
        # The keys the footer last drew; redrawing rebuilds every footer key.
        self._drawn_bindings = None
        # Last view the user chose per profile ("run", "debug" or "shell").
        self._last_view: dict[str, str] = {}
        # One shell per project root, kept alive while other profiles are shown.
        self._shells: dict[Path, TerminalPane] = {}
        # Roots whose shell the user exited: hidden for every profile until T reopens it.
        self._ended_shells: set[Path] = set()
        # Shells still starting. Bash starts outside the key handler, so Code keeps
        # handling keys meanwhile, and quitting cancels a startup that hangs.
        self._shell_openings: set[asyncio.Task] = set()
        # Branch each profile was launched from; a live session keeps showing it after a checkout.
        self._launch_branches: dict[str, str | None] = {}
        self._run_button = Button("▶ Run", id="code-run")
        self._time_button = Button("Timestamp: On", id="code-all-output-time", compact=True)
        self._copy_button = Button("Copy all", id="code-all-output-copy", compact=True)
        self._scroll_button = Button("H-scroll: Off", id="code-all-output-scroll", compact=True)
        self._follow_button = Button("Follow: On", id="code-all-output-follow", compact=True)
        self._filter = Input(placeholder="Filter lines", id="code-all-output-filter",
                             compact=True)
        self._debug_button = Button("Debug", id="code-debug-start")
        self._reconnect_button = Button("Reconnect", id="code-reconnect")
        self._reconnect_button.display = False
        self._stop_button = Button("Stop", id="code-stop", disabled=True)
        self._shells_button = Button("", id="code-shells-close")
        self._shells_button.tooltip = "Close open shell (Shift+T)"
        self._shells_button.display = False
        self._run_state = Static(
            "Ready. Select a profile and press F5.", id="code-run-state", markup=False
        )
        self._branch = BranchLabel("", id="code-branch", markup=False)
        self._branch.tooltip = "Switch branch"
        self._branch.display = False
        # Observer: runs and debug sessions push their output here, tagged by profile, so
        # one view can show them together without either knowing about that view.
        self._all_output = SelectableRichLog(
            lambda: self.combined.lines, id="code-all-output", max_lines=MAX_LINES,
            markup=False, wrap=True)
        self._all_profiles = Horizontal(id="code-all-output-profiles")
        self._rendered_all_profiles: tuple[str, ...] = ()
        # Header row (the timestamp and copy buttons) above the log; the pane is what shows
        # and hides
        self._all_pane = Vertical(
            Horizontal(self._time_button, self._scroll_button, self._follow_button,
                       self._copy_button, self._filter, id="code-all-output-header"),
            self._all_profiles,
            self._all_output, id="code-all-output-pane",
        )
        self._all_pane.border_title = "All output · A to go back"
        self._all_pane.display = False
        self.combined = CombinedOutput(
            self._all_output_line, on_profiles=self._sync_all_output_profiles
        )
        self._pane = CodeTerminal(
            self._run_context_state, combined=self.combined, id="code-terminal",
            escape_hook=lambda: self.query_one("#code-projects", DataTable).focus(),
        )
        profiles = Vertical(
            # The count sits at the right end of the title row.
            Horizontal(
                Static("PROFILES", id="code-title"),
                Static("", id="code-count"),
                id="code-title-row", classes="pane-title",
            ),
            Static("", id="code-status", markup=False),
            ListFilter("#code-projects", id="code-filter"),
            DataTable(id="code-projects", cursor_type="row", zebra_stripes=True,
                      show_header=False),
            PaneSplitter(id="code-profiles-splitter"),
            id="code-profiles-pane",
        )
        # The debug panel is built first so it can sit beside the editor inside the browser.
        self._debug = CodeDebug(None, self._state, self._debug_finished, self.combined)
        self._debug.border_title = "Debug"
        # Ctrl+F searches the output shown below it: the run terminal or the debug output.
        self._search = OutputSearch(id="code-search")
        self._search.display = False
        self._search_target = None
        self._search_matches: list[tuple[int, int, int]] = []
        self._search_index = -1
        self._bottom = Vertical(
            PaneSplitter(id="code-bottom-splitter"),
            self._search, self._pane, self._debug.output, self._all_pane, self._debug.console,
            self._debug.input, id="code-bottom")
        self._browser = SourceBrowser(
            sidebar_header=profiles, editor_side=self._debug, bottom=self._bottom
        )
        self._debug.browser = self._browser

    def compose(self) -> ComposeResult:
        with Horizontal(id="code-actions"):
            yield self._run_button
            yield self._debug_button
            yield self._reconnect_button
            yield self._stop_button
            yield Button("↻ Reload", id="code-reload")
            yield Button("All output", id="code-all-output-button")
            yield self._shells_button
            yield self._run_state
            yield self._branch
        yield self._browser

    def toggle_terminal(self) -> None:
        """O collapses the bottom area: run terminal or debug output."""
        self._bottom.display = not self._bottom.display
        if not self._bottom.display and self.app.focused in self._bottom.query("*"):
            self.query_one("#code-projects", DataTable).focus()

    def _show_bottom(self) -> None:
        self._bottom.display = True

    def _all_output_line(self, line: Text) -> None:
        # Hidden, the log would queue every line until shown; CombinedOutput keeps them.
        if self._all_pane.display:
            self._all_output.write(line)

    @on(Button.Pressed, "#code-all-output-button")
    def action_toggle_all_output(self) -> None:
        """A shows every profile's output together in the bottom area, or goes back."""
        show = not self._all_pane.display
        self._all_pane.display = show
        if show:
            self._show_bottom()
            self._sync_all_output_profiles(self.combined.profiles)
            self._redraw_all_output()
        self._apply_view(self._highlighted_profile())

    def _sync_all_output_profiles(self, profiles: tuple[str, ...]) -> None:
        if not self._all_profiles.is_mounted:
            return
        self._all_profiles.display = bool(profiles)
        if profiles == self._rendered_all_profiles:
            return
        self._rendered_all_profiles = profiles
        self._all_profiles.remove_children()
        self._all_profiles.mount_all(
            ProfileToggle(
                profile,
                color=self.combined.profile_color(profile),
                shown=profile not in self.combined.hidden_profiles,
            )
            for profile in profiles
        )
        self._update_all_output_title()

    def _update_all_output_title(self) -> None:
        hidden = len(self.combined.hidden_profiles.intersection(self.combined.profiles))
        suffix = f" · {hidden} hidden" if hidden else ""
        self._all_pane.border_title = f"All output{suffix} · A to go back"

    @on(ProfileToggle.Toggled)
    def _all_output_profile_toggled(self, event: ProfileToggle.Toggled) -> None:
        if event.toggle.shown:
            self.combined.hidden_profiles.discard(event.toggle.profile)
        else:
            self.combined.hidden_profiles.add(event.toggle.profile)
        self._update_all_output_title()
        if self._all_pane.display:
            self._redraw_all_output()

    def _redraw_all_output(self) -> None:
        self._all_output.redraw()

    @on(Button.Pressed, "#code-all-output-scroll")
    def toggle_all_output_scroll(self) -> None:
        """Off wraps lines to the view; on keeps each line whole and scrolls sideways."""
        self._all_output.wrap = not self._all_output.wrap
        self._scroll_button.label = "H-scroll: Off" if self._all_output.wrap else "H-scroll: On"
        self._scroll_button.refresh(layout=True)
        if self._all_pane.display:
            self._redraw_all_output()

    @on(Input.Changed, "#code-all-output-filter")
    def all_output_filter_changed(self, event: Input.Changed) -> None:
        """Show only the lines that contain the text, as they are shown."""
        event.stop()
        self.combined.query = event.value
        if self._all_pane.display:
            self._redraw_all_output()

    @on(Button.Pressed, "#code-all-output-follow")
    def toggle_all_output_follow(self) -> None:
        """On keeps the view at the newest line; off leaves it where the user is reading."""
        log = self._all_output
        log.auto_scroll = not log.auto_scroll
        self._follow_button.label = "Follow: On" if log.auto_scroll else "Follow: Off"
        self._follow_button.refresh(layout=True)
        if log.auto_scroll:
            log.scroll_end(animate=False)

    @on(Button.Pressed, "#code-all-output-copy")
    def copy_all_output(self) -> None:
        """Copy every kept line as shown, with the time only while Timestamp is on."""
        self.app.copy_selection(self.combined.plain_text())

    @on(Button.Pressed, "#code-all-output-time")
    def toggle_all_output_time(self) -> None:
        """Show or hide the arrival time that leads each line of All output."""
        self.combined.timestamps = not self.combined.timestamps
        self._time_button.label = (
            "Timestamp: On" if self.combined.timestamps else "Timestamp: Off")
        # The label changes length, and a Button keeps its old width until laid out again
        self._time_button.refresh(layout=True)
        if self._all_pane.display:
            self._redraw_all_output()

    def _leave_all_output(self) -> None:
        # Acting on one profile shows that profile's own view.
        self._all_pane.display = False

    def on_mount(self) -> None:
        self.screen.bindings_updated_signal.subscribe(self, self._bindings_drawn)
        # Wide enough for the cursor highlight to span the sidebar.
        self._profile_column = self.query_one("#code-projects", DataTable).add_column(
            "Profile", width=26)
        if self._profile_rows != DEFAULT_PROFILE_ROWS:
            self.query_one("#code-projects", DataTable).styles.height = self._profile_rows
        if self._saved_bottom_rows is not None:
            self._bottom.styles.height = max(4, self._saved_bottom_rows)
        self.reload_profiles()
        self.set_interval(STATUS_REFRESH_SECONDS, self._refresh_status_icons)

    @on(Button.Pressed, "#code-reload")
    def reload_profiles(self) -> None:
        table = self.query_one("#code-projects", DataTable)
        selected = None
        if table.row_count:
            selected = table.ordered_rows[table.cursor_row].key.value
        table.clear()
        self._profiles = {}
        query = self.query_one("#code-filter", ListFilter).value
        try:
            profiles = self.store.profiles()
            live = {
                context.profile.name: context.profile
                for context in [*self._pane.contexts.values(), *self._debug.contexts.values()]
                if (
                    getattr(context, 'pending', False) or context.active
                    or getattr(context, 'stopping', False)
                    or getattr(context, 'unexpected_disconnect', False)
                )
            }
            profiles = [live.pop(profile.name, profile) for profile in profiles]
            profiles.extend(live.values())
            self._profiles = {profile.name: profile for profile in profiles}
            shown = [profile for profile in profiles if matches(query, profile.name)]
            for profile in shown:
                table.add_row(self._profile_label(profile), key=profile.name)
            keys = [profile.name for profile in shown]
            if selected in keys:
                table.move_cursor(row=keys.index(selected))
            # The count lives in the title; the status line only explains problems.
            message = (
                ""
                if profiles
                else f"No code profiles. Open launch.json to register projects: {self.store.path}"
            )
        except ConfigurationError as error:
            live = {
                context.profile.name: context.profile
                for context in [*self._pane.contexts.values(), *self._debug.contexts.values()]
                if (
                    getattr(context, 'pending', False) or context.active
                    or getattr(context, 'stopping', False)
                    or getattr(context, 'unexpected_disconnect', False)
                )
            }
            self._profiles = live
            for profile in live.values():
                if matches(query, profile.name):
                    table.add_row(self._profile_label(profile), key=profile.name)
            message = str(error)
        status = self.query_one("#code-status", Static)
        status.update(message)
        status.display = bool(message)
        total = len(self._profiles)
        # While filtering, the title shows how many of all the profiles match.
        self.query_one("#code-count", Static).update(
            f"{table.row_count}/{total}" if query and total else str(total) if total else ""
        )
        self.select_source_project()

    @on(DataTable.RowHighlighted, "#code-projects")
    def select_source_project(self):
        table = self.query_one("#code-projects", DataTable)
        profile = None
        if table.row_count:
            profile = self._profiles.get(table.ordered_rows[table.cursor_row].key.value)
        self._debug.select_profile(profile)
        debug_context = self._debug.selected
        if debug_context is not None and (
            debug_context.active or debug_context.unexpected_disconnect
        ):
            self._pane.select_profile(None)
        else:
            self._pane.select_profile(profile)
        pinned = self._pane.selected_context
        debug_pinned = debug_context is not None and (
            debug_context.active or debug_context.stopping
            or debug_context.unexpected_disconnect
        )
        run_pinned = pinned is not None and (
            pinned.pending or pinned.active or pinned.stopping
        )
        source_profile = (
            debug_context.profile if debug_pinned
            else pinned.profile if run_pinned
            else profile
        )
        self.query_one(SourceBrowser).set_project(
            source_profile.root if source_profile is not None else None
        )
        run_context = self._pane.selected_context
        debug_context = self._debug.selected
        # The status line describes the view that is actually shown.
        if self._apply_view(profile) == "debug" and debug_context is not None:
            self._state(debug_context.state)
        elif run_context is not None:
            self._state(run_context.state)
        elif profile is not None:
            self._state(f"Ready: {profile.name}")
        selected = debug_context
        self._reconnect_button.display = bool(
            selected is not None and selected.unexpected_disconnect
        )
        self._stop_button.label = (
            "Disconnect" if selected is not None and selected.profile.attach is not None
            and (selected.active or selected.unexpected_disconnect) else "Stop"
        )
        self._sync_controls()

    def _apply_view(self, profile):
        """Show exactly one of the run terminal, the debug panel or the shell."""
        root = self._browser.root_path
        shell = self._shells.get(root)
        shell_view = (
            shell is not None and root not in self._ended_shells
            and self._last_view.get(profile.name if profile else "") == "shell"
        )
        for pane in self._shells.values():
            pane.display = shell_view and pane is shell
        run = self._pane.selected_context
        debug = self._debug.selected
        run_live = bool(run and (run.pending or run.active or run.stopping))
        debug_live = bool(debug and (
            debug.active or debug.stopping or debug.unexpected_disconnect
        ))
        if debug_live:
            view = "debug"
        elif run_live or debug is None:
            view = "run"
        elif run is None:
            view = "debug"
        else:
            view = self._last_view.get(profile.name if profile else "", "run")
        if shell_view:
            view = "shell"
        # The side panel is for live sessions; a finished one keeps only its output below.
        self._debug.display = debug_live if shell_view else view == "debug" and debug_live
        self._debug.output.display = view == "debug"
        self._pane.display = view == "run" and run is not None
        if self._all_pane.display:
            for pane in self._shells.values():
                pane.display = False
            self._debug.output.display = False
            self._pane.display = False
        self._debug.sync_input()
        if self._search.display and not self._search_target_shown(self._search_target):
            self._close_search(focus=False)
        return view

    async def action_toggle_shell(self) -> None:
        """Show the project's shell, opening it if needed, or go back to the run output."""
        root = self._browser.root_path
        profile = self._highlighted_profile()
        if root is None or self._shutting_down:
            return
        name = profile.name if profile is not None else ""
        self._leave_all_output()
        shell = self._shells.get(root)
        if shell is not None and shell.display and shell.active:
            self._last_view.pop(name, None)  # Back to whatever run/debug would show.
            self._apply_view(profile)
            return
        if shell is None:
            shell = TerminalPane(
                classes="code-shell",
                host_shell=self._host_shell,
                escape_hook=lambda: self.query_one("#code-projects", DataTable).focus(),
                exit_hook=lambda: self._shell_exited(root, shell),
                # The border follows the folder the shell is in after a cd.
                cwd_hook=lambda folder: setattr(
                    shell, "border_title", f"Shell · {_display_path(folder)}"),
            )
            shell.border_title = f"Shell · {_display_path(root)}"
            self._shells[root] = shell
            await self._bottom.mount(shell)
        self._last_view[name] = "shell"
        self._ended_shells.discard(root)
        self._show_bottom()
        self._apply_view(profile)
        if shell.active:
            shell.focus()
            return
        if any(not task.done() for task in self._shell_openings):
            return  # One startup at a time; T again does not start a second Bash.

        async def open_shell() -> None:
            try:
                await shell.open_host(root)  # Focuses the shell once it runs.
            except TerminalUnavailable as error:
                if not self._shutting_down:
                    self._state(f"Shell unavailable: {error}")
            else:
                if not self._shutting_down:
                    self._sync_shells_indicator()
                    self._refresh_footer()

        task = asyncio.create_task(open_shell())
        self._shell_openings.add(task)
        task.add_done_callback(self._shell_openings.discard)

    def _state(self, message):
        self._run_state.update(message)

    def _debug_finished(self, unexpected_disconnect=False):
        self._reconnect_button.display = bool(unexpected_disconnect)
        debug_context = self._debug.selected
        if debug_context is not None and not self._shutting_down:
            # A session can end on its own (e.g. after Continue); drop the empty side panel.
            if self._apply_view(debug_context.profile) == "debug":
                self._state(debug_context.state)
            self._keep_focus()
        self._sync_controls()

    def _keep_focus(self):
        """Move the keys to the profiles when the focused pane was just hidden.

        Without a focused widget, keys skip this workspace and Ctrl/Alt+arrows stop working.
        """
        if not self.display:
            return  # Another area is open; its keys are not ours to move.
        focused = self.app.focused
        if focused is None or (self in focused.ancestors and not self._shown(focused)):
            self.query_one("#code-projects").focus()

    def _sync_controls(self):
        run_context = self._pane.selected_context
        debug_context = self._debug.selected
        run_selected = bool(run_context and (
            run_context.pending or run_context.active or run_context.stopping
        ))
        debug_selected = bool(debug_context and (
            debug_context.active or debug_context.stopping
            or debug_context.unexpected_disconnect
        ))
        self._run_button.disabled = self._shutting_down
        self._debug_button.disabled = self._shutting_down
        self._stop_button.disabled = not (run_selected or debug_selected)
        self._stop_button.label = (
            "Disconnect" if debug_selected and debug_context.profile.attach is not None
            else "Stop"
        )
        if debug_selected:
            branch = self._launch_branches.get(debug_context.profile.name)
        elif run_selected:
            branch = self._launch_branches.get(run_context.profile.name)
        else:
            profile = self._highlighted_profile()
            branch = current_branch(profile.root) if profile is not None else None
        self._branch.update(f"⎇ {branch}" if branch else "")
        self._branch.display = bool(branch)
        self._sync_shells_indicator()
        self._refresh_status_icons()
        # R switches between Restart and Reload as the selection goes live or stops.
        self._refresh_footer()

    def _offered_bindings(self):
        return tuple(
            (key, binding.action, binding.description, enabled, tooltip)
            for key, (_, binding, enabled, tooltip) in self.screen.active_bindings.items()
        )

    def _refresh_footer(self) -> None:
        """Redraw the footer only when the keys it offers changed.

        Textual rebuilds the whole footer on every refresh, which made each move between
        profiles visibly slow while the keys stayed the same.
        """
        try:
            unchanged = self._offered_bindings() == self._drawn_bindings
        except NoMatches:
            unchanged = False  # Still mounting: redraw, as before.
        if not unchanged:
            self.refresh_bindings()

    def _bindings_drawn(self, _screen) -> None:
        # Any refresh (ours, a focus change, Textual's own) leaves these keys drawn.
        try:
            self._drawn_bindings = self._offered_bindings()
        except NoMatches:
            # Still mounting: unknown, so the next change redraws the footer.
            self._drawn_bindings = None

    def _profile_status(self, profile):
        debug = self._debug.context_for(profile)
        if debug is not None and (debug.active or debug.stopping):
            return "debug"
        run = self._pane.contexts.get(profile.name)
        if run is not None and (run.pending or run.active or run.stopping):
            return "run"
        return None

    def _profile_label(self, profile):
        status = self._profile_status(profile)
        if status is None:
            return profile.name
        icon, color = STATUS_ICONS[status]
        return Text.assemble((icon, theme_style(self.app, color, bold=True)), f" {profile.name}")

    def _refresh_status_icons(self, force=False):
        tables = self.query("#code-projects")
        if not tables:
            return
        table = tables.first()
        for row_key in list(table.rows):
            profile = self._profiles.get(row_key.value)
            if profile is None:
                continue
            label = self._profile_label(profile)
            if force or str(table.get_cell(row_key, self._profile_column)) != str(label):
                table.update_cell(row_key, self._profile_column, label)

    def _highlighted_profile(self):
        # Session callbacks can arrive while the area unmounts; there is nothing to show then.
        tables = self.query("#code-projects")
        if not tables or not tables.first().row_count:
            return None
        table = tables.first()
        return self._profiles.get(table.ordered_rows[table.cursor_row].key.value)

    def _search_target_shown(self, target) -> bool:
        return target is not None and target.display and self._bottom.display

    def _visible_output(self):
        """The output Ctrl+F searches: the run terminal or the debug output on view."""
        if self._pane.display and self._pane.selected_context is not None:
            return self._pane
        output = self._debug.output
        if output.display and output.lines:
            return output
        return None

    def action_search_output(self) -> None:
        if self._all_pane.display and self._bottom.display:
            self._filter.focus()
            return
        target = self._visible_output()
        if target is None:
            self.app.notify("No output to search yet.", timeout=3)
            return
        if self._search_target is not None and self._search_target is not target:
            self._search_target.show_match(None)
        self._search_target = target
        self._search.display = True
        search = self.query_one("#code-search-input", SearchInput)
        search.focus()
        self._run_search(search.value)

    @on(CodeTerminal.SearchRequested)
    def _terminal_search(self, event) -> None:
        event.stop()
        self.action_search_output()

    @on(Input.Changed, "#code-search-input")
    def _search_changed(self, event) -> None:
        event.stop()
        self._run_search(event.value)

    def _run_search(self, query: str) -> None:
        target = self._search_target
        if target is None:
            return
        self._search_matches = find_matches(target.search_lines(), query)
        # The most recent match first, as output is read from the bottom.
        self._search_index = len(self._search_matches) - 1
        self._show_search_match()

    @on(SearchInput.Step)
    def _search_step(self, event) -> None:
        event.stop()
        if self._search_matches:
            count = len(self._search_matches)
            self._search_index = (self._search_index + event.direction) % count
            self._show_search_match()

    def _show_search_match(self) -> None:
        if self._search_target is None:
            return
        query = self.query_one("#code-search-input", SearchInput).value
        if not self._search_matches:
            self._search_target.show_match(None)
            self._search.show_status("No matches" if query else "")
            return
        self._search_target.show_match(self._search_matches[self._search_index])
        self._search.show_status(f"{self._search_index + 1} of {len(self._search_matches)}")

    @on(SearchInput.Close)
    def _search_closed(self, event) -> None:
        event.stop()
        self._close_search(focus=True)

    def _close_search(self, *, focus: bool) -> None:
        target = self._search_target
        self._search.display = False
        self._search_target, self._search_matches, self._search_index = None, [], -1
        if target is not None:
            target.show_match(None)
            if focus and target.focusable and target.display:
                target.focus()
                return
        if focus:
            self.query_one("#code-projects", DataTable).focus()

    def action_find_text(self) -> None:
        self._find_in_project(TEXT)

    def action_find_file(self) -> None:
        self._find_in_project(FILES)

    def _find_in_project(self, mode: str) -> None:
        browser = self.query_one(SourceBrowser)
        root = browser.root_path
        if root is None:
            return

        def open_found(found):
            if found is None:
                return
            path, line = found
            if browser.open_source(root, root / path, line):
                browser.query_one(SourceText).focus()

        self.app.push_screen(ProjectFinder(root, mode), open_found)

    @on(BranchLabel.Clicked)
    def action_switch_branch(self) -> None:
        self._branch_clicked()

    def _branch_clicked(self) -> None:
        profile = self._highlighted_profile()
        if profile is None or self._shutting_down:
            return
        self.run_worker(self._switch_branch(profile), group="branch-switch", exclusive=True)

    async def _live_profile_in_repository(self, repository):
        """Name a running or debugging profile whose code comes from ``repository``."""
        for other in self._profiles.values():
            if self._profile_status(other) is None:
                continue
            try:
                if await asyncio.to_thread(repository_root, other.root) == repository:
                    return other.name
            except GitError:
                continue
        return None

    async def _refuse_if_live(self, repository) -> bool:
        live = await self._live_profile_in_repository(repository)
        if live is not None:
            # Changing the files under a live process leaves its code and breakpoints out of step.
            self.app.notify(
                f"Stop {live} before switching branches; it runs from this repository.",
                severity="warning",
            )
        return live is not None

    async def _switch_branch(self, profile) -> None:
        try:
            repository = await asyncio.to_thread(repository_root, profile.root)
            branches = await asyncio.to_thread(local_branches, profile.root)
        except GitError as error:
            self.app.notify(f"Unable to list branches: {error}", severity="warning")
            return
        if await self._refuse_if_live(repository):
            return
        current = current_branch(profile.root)
        choice = await self.app.push_screen_wait(BranchPicker(branches, current))
        if choice is None or choice == current:
            return
        # A profile may have started while the list was open.
        if await self._refuse_if_live(repository):
            return
        try:
            await asyncio.to_thread(switch_branch, profile.root, choice)
        except GitError as error:
            self.app.notify(f"Unable to switch to {choice}: {error}", severity="error")
            return
        self.query_one(SourceBrowser).reload()
        self._sync_controls()
        self.app.notify(f"Switched to {choice}.")

    def set_host_shell(self, shell: str) -> None:
        """The next T opens this shell; shells already running are left alone."""
        self._host_shell = shell
        for pane in self._shells.values():
            pane.host_shell = shell

    def _remember_launch_branch(self, profile):
        self._launch_branches[profile.name] = current_branch(profile.root)

    def _run_context_state(self, profile, message):
        if self._pane.selected_context is not None and (
            self._pane.selected_context.profile.name == profile.name
        ):
            self._state(message)
            self._sync_controls()

    @on(Button.Pressed, "#code-run")
    def run_selected(self):
        if self._shutting_down:
            return
        table = self.query_one("#code-projects", DataTable)
        if not table.row_count:
            self._state("No Code profile selected. Open code launch.json to add one.")
            return
        profile = self._profiles[table.ordered_rows[table.cursor_row].key.value]
        debug_context = self._debug.context_for(profile)
        if debug_context is not None and (
            debug_context.active or debug_context.stopping or debug_context.unexpected_disconnect
        ):
            self._last_view[profile.name] = "debug"
            self._debug.select_context(debug_context)
            self._pane.display = False
            self._state(debug_context.state)
            self._debug.resume("continue_execution")
            self._sync_controls()
            return
        run_context = self._pane.contexts.get(profile.name)
        if run_context is not None and (
            run_context.pending or run_context.active or run_context.stopping
        ):
            self._last_view[profile.name] = "run"
            self._pane.select_profile(profile)
            self._debug.display = False
            self._state(run_context.state)
            self._sync_controls()
            return
        if not profile.command:
            message = (
                f"{profile.name} is attach-only. Use Shift+F5 to connect; "
                "F5 does not start a local process."
            )
            self._state(message)
            self.app.notify(message, severity="warning")
            return
        self._last_view[profile.name] = "run"
        self._leave_all_output()
        self._debug.display = False
        context, created = self._pane.prepare_profile(profile)
        self._pane.display = True
        self._show_bottom()
        if created:
            self.combined.mark(profile.name, "started")
            self._remember_launch_branch(profile)
            context.start_task = asyncio.create_task(self._start(profile))
            context.start_task.add_done_callback(
                lambda task, profile=profile: self._run_start_finished(profile, task)
            )
        self._sync_controls()

    @on(Button.Pressed, "#code-reconnect")
    def reconnect(self):
        if (
            self._shutting_down
            or self._debug.profile is None
            or self._debug.profile.attach is None
        ):
            return
        profile = self._debug.profile
        run_context = self._pane.contexts.get(profile.name)
        if run_context is not None and (
            run_context.pending or run_context.active or run_context.stopping
        ):
            return
        self._reconnect_button.display = False
        self._last_view[profile.name] = "debug"
        self._leave_all_output()
        self.combined.mark(profile.name, "started")
        self._remember_launch_branch(profile)
        self._debug.start(profile)
        self._sync_controls()
        self._stop_button.label = "Disconnect"

    @on(Button.Pressed, "#code-debug-start")
    def debug_selected(self):
        self._reconnect_button.display = False
        if self._shutting_down:
            return
        table = self.query_one("#code-projects", DataTable)
        if not table.row_count:
            self._state("No Code profile selected. Open code launch.json to add one.")
            return
        profile = self._profiles[table.ordered_rows[table.cursor_row].key.value]
        run_context = self._pane.contexts.get(profile.name)
        if run_context is not None and (
            run_context.pending or run_context.active or run_context.stopping
        ):
            self._last_view[profile.name] = "run"
            self._pane.select_profile(profile)
            self._pane.display = True
            self._debug.display = False
            self._state(run_context.state)
            self._sync_controls()
            return
        debug_context = self._debug.context_for(profile)
        if debug_context is not None and debug_context.active:
            self._last_view[profile.name] = "debug"
            self._debug.select_context(debug_context)
            self._pane.display = False
            self._state(debug_context.state)
            self._sync_controls()
            return
        self._last_view[profile.name] = "debug"
        self._leave_all_output()
        self._pane.display = False
        self._show_bottom()
        self._remember_launch_branch(profile)
        self._debug.start(profile)
        self._sync_controls()

    def _active_shell_roots(self) -> list[Path]:
        return [root for root, pane in self._shells.items() if pane.active]

    def _sync_shells_indicator(self) -> None:
        count = len(self._active_shell_roots())
        self._shells_button.display = count > 0
        if count > 0:
            self._shells_button.label = f"Shells: {count}"
            self._shells_button.refresh(layout=True)

    @on(Button.Pressed, "#code-shells-close")
    async def action_close_shell(self) -> None:
        """Shift+T (or clicking Shells: N) closes the current project's shell, or any open one."""
        if self._shutting_down:
            return
        active_roots = self._active_shell_roots()
        if not active_roots:
            return
        root = self._browser.root_path
        target = root if root in active_roots else active_roots[-1]
        shell = self._shells[target]
        await shell.close_session()
        self._shell_exited(target, shell)
        self.app.notify(f"Closed shell · {_display_path(target)}", timeout=2)

    def _shell_exited(self, root: Path, shell: TerminalPane) -> None:
        """`exit` hides the shell; the next T opens a new one in the same folder."""
        if self._shutting_down:
            return
        had_focus = self.app.focused is shell
        self._ended_shells.add(root)
        self._apply_view(self._highlighted_profile())
        self._sync_shells_indicator()
        self._refresh_footer()
        if had_focus:
            self.query_one("#code-projects", DataTable).focus()

    def check_action(self, action, parameters):
        if action == "clear_profiles_filter":
            # Esc in the profile list clears a kept filter.
            focused = self.app.focused
            return bool(self.query_one("#code-filter", ListFilter).value
                        and focused is not None and focused.id == "code-projects")
        if action in {
            "stop_run", "resize_profiles", "reload_profiles", "restart_run", "focus_prompt",
            "filter_profiles", "cycle_exceptions", "focus_console", "switch_branch",
            "toggle_shell", "close_shell", "toggle_all_output",
            "find_text", "find_file",
        }:
            focused = self.app.focused
            # A text field or a live terminal types the letter instead.
            if isinstance(focused, Input) or (
                isinstance(focused, TerminalPane) and focused.active
            ):
                return False
        if action == "close_shell":
            return bool(self._active_shell_roots())
        if action == "toggle_shell" and self._browser.root_path is None:
            return False  # No profile, so no project to open a shell in.
        if action == "switch_branch" and not self._branch.display:
            return False  # The profile's folder is not in a Git repository.
        if action in {"find_text", "find_file"} and (
            self.query_one(SourceBrowser).root_path is None
        ):
            return False  # No profile, so no project to search.
        if action in {"restart_run", "reload_profiles"}:
            # Exactly one of them owns R, so the footer names what it will do.
            profile = self._highlighted_profile()
            live = profile is not None and self._profile_status(profile) is not None
            if (action == "restart_run") != live:
                return False
        if action == "focus_prompt" and self._prompt_target() is None:
            return False
        if action == "focus_console" and not (
            self._debug.display and self._debug.console.display
        ):
            return False
        if action == "focus_pane":
            focused = self.app.focused
            # Text fields and live terminals keep Ctrl/Alt+arrows for themselves.
            if isinstance(focused, Input) or (
                isinstance(focused, TerminalPane) and focused.active
            ):
                return False
        return True

    def action_filter_profiles(self) -> None:
        self.query_one("#code-filter", ListFilter).open()

    def action_clear_profiles_filter(self) -> None:
        self.query_one("#code-filter", ListFilter).action_clear_filter()

    @on(Input.Changed, "#code-filter")
    def _filter_changed(self) -> None:
        self.reload_profiles()

    def _prompt_target(self):
        """Where the live program reads its input, or None."""
        if self._debug.display and self._debug.input.display:
            return self._debug.input
        if self._pane.display and self._pane.active:
            return self._pane
        return None

    def action_focus_prompt(self) -> None:
        target = self._prompt_target()
        if target is not None:
            target.focus()

    def _shown(self, widget) -> bool:
        """Whether the widget and every container up to this workspace are displayed."""
        node = widget
        while node is not None and node is not self:
            if not node.display:
                return False
            node = node.parent
        return True

    def action_focus_pane(self, step: int) -> None:
        panes = [pane for selector in PANES for pane in self.query(selector)
                 if pane.focusable and self._shown(pane)]
        if not panes:
            return
        focused = self.app.focused
        current = next((index for index, pane in enumerate(panes)
                        if focused is pane or (focused is not None and pane in focused.ancestors)),
                       None)
        if current is None:
            # From a button or another widget, start at the profiles.
            panes[0].focus()
            return
        # Past either end, wrap around to the other one.
        panes[(current + step) % len(panes)].focus()

    def recolor(self):
        """After a theme change, draw the profile icons and both panels again."""
        self._refresh_status_icons(force=True)
        self._debug.recolor()
        self.query_one(SourceBrowser).recolor()

    def toggle_breakpoint(self):
        browser = self.query_one(SourceBrowser)
        if browser.file_path is None:
            self.app.notify(
                "Open a source file before toggling a breakpoint.", severity="warning"
            )
            return
        browser.toggle_breakpoint()

    def edit_breakpoint(self):
        browser = self.query_one(SourceBrowser)
        if browser.file_path is None:
            self.app.notify(
                "Open a source file before editing a breakpoint.", severity="warning"
            )
            return
        browser.edit_breakpoint()

    @on(SourceBrowser.BreakpointsChanged)
    def breakpoints_changed(self, event):
        self._debug.breakpoints_changed(event)

    def debug_control(self, command):
        self._debug.resume(command)

    def run_to_cursor(self):
        """Ctrl+F10: continue to the source cursor's line, then pause there."""
        browser = self.query_one(SourceBrowser)
        if browser.file_path is None:
            self.app.notify("Open a source file and place the cursor on a line.",
                            severity="warning")
            return
        line = browser.query_one("#source-text").cursor_location[0] + 1
        problem = self._debug.run_to_cursor(browser.file_path, line)
        if problem:
            self.app.notify(problem, severity="warning")

    async def _start(self, profile):
        context = self._pane.contexts.get(profile.name)
        if context is not None:
            await self._pane.start_context(context)

    def _run_start_finished(self, profile, task):
        context = self._pane.contexts.get(profile.name)
        if (
            context is not None and context.start_task is task
            and context.pending and task.done()
        ):
            context.pending = False
            context.active = False
            if task.cancelled():
                context.state = "Stopped"
            elif task.exception() is not None:
                # Never hide a failed start behind a Ready state.
                context.state = f"Unable to run {profile.name}: {task.exception()}"
            else:
                context.state = f"Ready: {profile.name}"
            if self._pane.selected_context is context:
                self._state(context.state)
                self._sync_controls()

    def action_resize_profiles(self, rows: int) -> None:
        self._set_profile_rows(self._profile_rows + rows)

    @on(PaneSplitter.Moved, "#code-profiles-splitter")
    def _splitter_moved(self, event) -> None:
        self._set_profile_rows(self._profile_rows + event.rows)

    def _save_layout(self, **changes: object) -> None:
        try:
            self._layout_store.update(**changes)
        except ConfigurationError:
            pass

    @on(PaneSplitter.Moved, "#code-bottom-splitter")
    def _bottom_splitter_moved(self, event) -> None:
        """Dragging the handle up makes the bottom area taller, down shorter."""
        editor = self.query_one("#source-editor-row")
        height = self._bottom.size.height - event.rows
        # The editor row keeps its own minimum height, and the bottom area its CSS minimum
        most = self._bottom.size.height + editor.size.height - editor.styles.min_height.value
        new_height = max(int(self._bottom.styles.min_height.value), min(height, int(most)))
        self._bottom.styles.height = new_height
        self._save_layout(code_bottom_rows=new_height)

    def _set_profile_rows(self, rows: int) -> None:
        """Resize the profile list, leaving the file tree at least MIN_TREE_ROWS."""
        table = self.query_one("#code-projects", DataTable)
        limit = rows
        tree = self.query("#source-tree")
        if tree and table.size.height:
            # The list and the tree share the room left by the fixed rows around them.
            limit = table.size.height + tree.first().size.height - MIN_TREE_ROWS
        self._profile_rows = max(MIN_PROFILE_ROWS, min(rows, limit))
        table.styles.height = self._profile_rows
        self._save_layout(code_profile_rows=self._profile_rows)

    def action_focus_console(self) -> None:
        self._debug.console.focus()

    def action_cycle_exceptions(self) -> None:
        profile = self._highlighted_profile()
        if profile is None or self._shutting_down:
            return
        mode = self._debug.cycle_exceptions(profile.root)
        self.app.notify(f"Exceptions: {mode} · {profile.name}")

    def action_reload_profiles(self) -> None:
        self.reload_profiles()

    async def action_restart_run(self) -> None:
        """Stop the highlighted live profile and launch it again in the same mode."""
        profile = self._highlighted_profile()
        mode = self._profile_status(profile) if profile is not None else None
        if mode is None or self._restarting or self._shutting_down:
            return
        self._restarting = True
        try:
            self._state(f"Restarting: {profile.name}")
            await self.stop()
            if self._profile_status(profile) is not None:
                # Stop did not finish; never start a second copy beside the old one.
                return
            # Like VS Code, a restart picks up launch.json edits.
            self.reload_profiles()
            if mode == "debug":
                self.debug_selected()
            else:
                self.run_selected()
        finally:
            self._restarting = False
            self._sync_controls()

    async def action_stop_run(self) -> None:
        await self.stop()

    @on(Button.Pressed, "#code-stop")
    async def stop(self):
        run_context = self._pane.selected_context
        if run_context is not None and (
            run_context.pending or run_context.active or run_context.stopping
        ):
            await self._pane.close_context(run_context)
            if self._pane.selected_context is run_context:
                self._state(run_context.state)
                if run_context.active:
                    self.app.notify(run_context.state, severity="warning")
            self._sync_controls()
            return
        debug_context = self._debug.selected
        disconnecting = bool(
            debug_context and debug_context.profile.attach is not None
            and (debug_context.active or debug_context.stopping
                 or debug_context.unexpected_disconnect)
        )
        if debug_context is None or not (
            debug_context.active or debug_context.stopping
            or debug_context.unexpected_disconnect
        ):
            self._sync_controls()
            return
        warning = await self._debug.close_context(debug_context)
        if self._debug.selected is debug_context:
            if debug_context.close_error:
                message = f"Stop incomplete: {debug_context.close_error} Press Stop to retry."
                self._state(message)
                self.app.notify(message, severity="warning")
            elif disconnecting and warning:
                message = f"Disconnected; target state UNKNOWN: {warning}"
                self._state(message)
                self.app.notify(message, severity="warning")
            else:
                self._state(
                    "Disconnected; target remains managed by Containers"
                    if disconnecting else "Stopped"
                )
            self._reconnect_button.display = False
        self._sync_controls()

    async def shutdown(self):
        self._shutting_down = True
        await self._pane.close_all()
        await self._debug.close_all()
        # A startup still running would start Bash after the close below.
        for task in list(self._shell_openings):
            task.cancel()
        await asyncio.gather(*self._shell_openings, return_exceptions=True)
        for shell in self._shells.values():
            await shell.close_session()

    async def on_unmount(self):
        await self.shutdown()
