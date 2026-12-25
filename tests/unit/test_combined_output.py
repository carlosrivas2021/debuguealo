"""The All output view: every run's and debug session's lines, tagged by profile."""

import json
import sys
from datetime import datetime

from test_code_project_store import configure
from test_tui_grouping import Docker, until
from textual.widgets import DataTable

from debugpilot.core.engine import DebugPilotEngine
from debugpilot.storage.config import Settings
from debugpilot.tui.app import DebugPilotApp
from debugpilot.tui.code_workspace import CodeWorkspace
from debugpilot.tui.combined_output import MAX_LINE_CHARS, PALETTE, CombinedOutput
from debugpilot.tui.pane_splitter import PaneSplitter

NOW = datetime(2026, 12, 13, 12, 4, 31, 482_000)
STAMP = "12:04:31.482 "


def pinned(**kwargs):
    return CombinedOutput(clock=lambda: NOW, **kwargs)


def plain(output):
    """Line text without the timestamp, which the clock tests cover."""
    return [line.plain.removeprefix(STAMP) if line.plain.startswith(STAMP) else line.plain
            for line in output.lines]


def test_lines_get_the_profile_prefix_once_their_newline_arrives():
    output = pinned()
    output.write("api", "one\ntw")
    assert plain(output) == ["[api] one"]
    output.write("api", "o\r\nthree\n")
    assert plain(output) == ["[api] one", "[api] two", "[api] three"]


def test_profiles_interleave_without_mixing_their_partial_lines():
    output = pinned()
    output.write("api", "a1 ")
    output.write("web", "w1\n")
    output.write("api", "a2\n")
    assert plain(output) == ["[web] w1", "[api] a1 a2"]


def test_each_profile_keeps_its_own_color():
    output = pinned()
    for profile in ("api", "web", "api"):
        output.write(profile, "x\n")
    styles = [line.spans[1].style for line in output.lines]
    assert styles[0] == styles[2] != styles[1]
    assert f"on {PALETTE[0]}" in str(styles[0]) and f"on {PALETTE[1]}" in str(styles[1])


def test_colors_are_kept_and_cursor_codes_are_dropped():
    output = pinned()
    output.write("api", "\x1b[2J\x1b[H\x1b]0;title\x07\x1b[31mred\x1b[0m ok\x1b[?25h\n")
    (line,) = output.lines
    assert line.plain == STAMP + "[api] red ok"
    assert [str(span.style) for span in line.spans[2:]] == ["color(1)"]
    assert line.style == ""  # the badge color never spills onto the text


def test_a_progress_bar_shows_its_last_state():
    output = pinned()
    output.write("api", "10%\r50%\r100%\r\ndone\n")
    assert plain(output) == ["[api] 100%", "[api] done"]


def test_flush_shows_an_unfinished_line_and_mark_follows_it():
    output = pinned()
    output.write("api", "prompt> ")
    output.mark("api", "Exited: 0")
    assert plain(output) == ["[api] prompt> ", "[api] ── Exited: 0 ──"]
    output.flush("api")
    assert len(output.lines) == 2


def test_a_line_without_a_newline_is_cut_at_the_cap():
    output = pinned()
    output.write("api", "x" * (MAX_LINE_CHARS * 2 + 5))
    head = len(STAMP) + len("[api] ")
    assert [len(line.plain) - head for line in output.lines] == [MAX_LINE_CHARS] * 2
    output.flush("api")
    assert len(output.lines[-1].plain) == head + 5


def test_only_the_newest_lines_are_kept_and_each_is_reported():
    seen = []
    output = pinned(on_line=seen.append, max_lines=3)
    output.write("api", "".join(f"{n}\n" for n in range(5)))
    assert plain(output) == ["[api] 2", "[api] 3", "[api] 4"] and len(seen) == 5


def test_debug_lines_arrive_one_per_call():
    output = pinned()
    output.write_line("api", "hello\n")
    output.write_line("api", "world")
    assert plain(output) == ["[api] hello", "[api] world"]


def test_every_line_starts_with_the_arrival_time_to_the_millisecond():
    output = pinned()
    output.write("api", "one\n")
    output.mark("api", "Exited: 0")
    assert [line.plain for line in output.lines] == [
        "12:04:31.482 [api] one", "12:04:31.482 [api] ── Exited: 0 ──",
    ]
    assert str(output.lines[0].spans[0].style) == "dim"


def test_hiding_timestamps_also_hides_them_on_lines_already_received():
    output = pinned()
    output.write("api", "one\n")
    output.timestamps = False
    output.write("api", "two\n")
    assert [line.plain for line in output.lines] == ["[api] one", "[api] two"]
    output.timestamps = True
    assert [line.plain for line in output.lines] == [STAMP + "[api] one", STAMP + "[api] two"]
    assert output.lines[0].style == ""  # only the time is dim, never the whole line


def test_the_profile_is_a_filled_badge_with_dark_text():
    output = pinned()
    output.write("api", "x\n")
    assert output.lines[0].plain[len(STAMP):len(STAMP) + 5] == "[api]"
    assert str(output.lines[0].spans[1].style) == f"bold black on {PALETTE[0]}"


def test_the_clock_reads_each_line_when_it_arrives():
    times = iter([datetime(2026, 1, 1, 9, 0, 0, 5_000), datetime(2026, 1, 1, 9, 0, 1, 250_000)])
    output = CombinedOutput(clock=lambda: next(times))
    output.write("api", "a\nb\n")
    assert [line.plain[:12] for line in output.lines] == ["09:00:00.005", "09:00:01.250"]


def two_profiles(monkeypatch, tmp_path):
    store = configure(monkeypatch, tmp_path)
    folders = [tmp_path / "orders", tmp_path / "catalog"]
    configurations = []
    for folder in folders:
        folder.mkdir()
        configurations.append({
            "name": folder.name.capitalize(), "workspaceFolder": str(folder),
            "command": [sys.executable, "-u", "-c", f"print('hello from {folder.name}')"],
        })
    store.path.write_text(json.dumps({"version": 1, "configurations": configurations}),
                          encoding="utf-8")
    return DebugPilotApp(DebugPilotEngine(Settings(), docker=Docker()), workspace=tmp_path)


async def test_a_shows_every_running_profile_together_and_goes_back(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        table = app.query_one("#code-projects", DataTable)
        table.focus()
        await pilot.press("f5")
        await pilot.press("down")
        await pilot.press("f5")
        await until(pilot, lambda: sum(
            "hello from" in text for text in plain(workspace.combined)) == 2)

        await pilot.press("a")
        log = workspace._all_output
        assert workspace._all_pane.display and not workspace._pane.display
        await until(pilot, lambda: len(log.lines) >= 2)
        text = "\n".join(strip.text for strip in log.lines)
        assert "[Orders] hello from orders" in text and "[Catalog] hello from catalog" in text

        await pilot.press("a")
        assert not workspace._all_pane.display and workspace._pane.display


async def test_the_all_output_button_does_what_a_does(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        assert await pilot.click("#code-all-output-button")
        # A Button ignores a second press during its short press effect
        await pilot.pause(0.3)
        assert workspace._all_pane.display
        assert await pilot.click("#code-all-output-button")
        await pilot.pause(0.3)
        assert not workspace._all_pane.display


async def test_the_time_button_hides_and_shows_the_time_in_the_open_view(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "hi\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        first = workspace.combined.lines[0].plain
        assert first[2] == ":" and "[Orders] hi" in first
        assert await pilot.click("#code-all-output-time")
        await pilot.pause(0.3)
        assert not workspace.combined.timestamps
        assert workspace.combined.lines[0].plain == "[Orders] hi"
        assert str(workspace._time_button.label) == "Timestamp: Off"
        # The wider label must fit, not be cut off at the old width
        assert workspace._time_button.region.width >= len("Timestamp: Off")
        assert await pilot.click("#code-all-output-time")
        await pilot.pause(0.3)
        assert workspace.combined.timestamps
        assert str(workspace._time_button.label) == "Timestamp: On"


async def test_the_time_button_sits_in_a_header_row_above_the_log(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        button, log = workspace._time_button.region, workspace._all_output.region
        pane = workspace._all_pane.region
        assert button.height == 1 and log.height >= 3
        # The pane's own top border, the button, then one blank row before the log
        assert button.y == pane.y + 1 and log.y - button.bottom == 1
        assert pane.y <= button.y < log.y and button.x >= pane.x
        assert button.bottom <= log.y



async def test_all_output_wraps_to_the_pane_width_not_the_console_width(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "word " * 80 + "\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.5)
        log = workspace._all_output
        pane = log.scrollable_content_region.width
        assert pane > 100
        widths = [strip.cell_length for strip in log.lines]
        # 400 characters plus the prefix fit in four rows of the wide pane, not six of 80
        assert 80 < max(widths) <= pane and len(widths) <= 5
        # A line that arrives while the view is open wraps the same way
        workspace.combined.write("Orders", "word " * 80 + "\n")
        await pilot.pause(0.3)
        assert 80 < max(strip.cell_length for strip in log.lines) <= pane


async def test_all_output_wraps_again_when_the_window_is_resized(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "word " * 80 + "\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        log = workspace._all_output
        wide = len(log.lines)
        await pilot.resize_terminal(100, 40)
        await pilot.pause(0.5)
        assert len(log.lines) > wide
        assert max(strip.cell_length for strip in log.lines) <= log.scrollable_content_region.width


async def test_text_in_all_output_can_be_selected(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "first\nsecond\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        log = workspace._all_output
        # Drag from the start of the first row to the end of the second
        await pilot.mouse_down(log, offset=(0, 0))
        await pilot.hover(log, offset=(60, 1))
        await pilot.mouse_up(log, offset=(60, 1))
        await pilot.pause(0.2)
        text = app.screen.get_selected_text()
        assert text and "[Orders] first" in text and "[Orders] second" in text


async def test_copy_all_copies_the_lines_as_shown(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    copied = []
    monkeypatch.setattr(DebugPilotApp, "copy_to_clipboard",
                        lambda self, text: copied.append(text))
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "one\n")
        workspace.combined.write("Catalog", "two\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        assert await pilot.click("#code-all-output-copy")
        await pilot.pause(0.3)
        lines = copied[-1].split("\n")
        assert lines[0][2] == ":" and lines[0].endswith("[Orders] one")
        assert lines[1].endswith("[Catalog] two")
        assert await pilot.click("#code-all-output-time")
        await pilot.pause(0.3)
        assert await pilot.click("#code-all-output-copy")
        await pilot.pause(0.3)
        assert copied[-1] == "[Orders] one\n[Catalog] two"


def test_plain_text_follows_the_timestamp_setting():
    output = CombinedOutput(clock=lambda: datetime(2026, 1, 1, 9, 8, 7, 654000))
    output.write("A", "x\n")
    assert output.plain_text() == "09:08:07.654 [A] x"
    output.timestamps = False
    assert output.plain_text() == "[A] x"
    assert CombinedOutput().plain_text() == ""


async def test_dragging_the_bottom_handle_resizes_the_bottom_area(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 50)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        await pilot.pause(0.3)
        bottom, handle = workspace._bottom, app.query_one("#code-bottom-splitter")
        editor = app.query_one("#source-editor-row")
        start, editor_start = bottom.size.height, editor.size.height
        profiles_before = app.query_one("#code-projects", DataTable).size.height

        top = handle.region.y
        await pilot.mouse_down(handle, offset=(5, 0))
        # Screen coordinates: the handle moves with the layout while it is dragged
        await pilot.hover(None, offset=(5 + handle.region.x, top - 4))
        await pilot.mouse_up(None, offset=(5 + handle.region.x, top - 4))
        await pilot.pause(0.3)
        assert bottom.size.height == start + 4
        assert editor.size.height == editor_start - 4
        # The profile list has its own handle and did not move
        assert app.query_one("#code-projects", DataTable).size.height == profiles_before

        # Dragged far down, the area stops at its minimum height
        workspace.post_message(PaneSplitter.Moved(handle, 500))
        await pilot.pause(0.3)
        assert bottom.size.height == 4
        # Dragged far up, the editor keeps its minimum height
        workspace.post_message(PaneSplitter.Moved(handle, -500))
        await pilot.pause(0.3)
        assert editor.size.height == 6


async def test_a_wide_banner_stays_whole_when_all_output_opens(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        banner = ["\x1b[32m┌" + "─" * 68 + "┐\x1b[0m", "│" + " Fiber ".center(68) + "│",
                  "└" + "─" * 68 + "┘"]
        for row in banner:
            workspace.combined.write("Orders", row + "\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.5)
        log = workspace._all_output
        # With the time and the badge each banner row is about 90 cells: one row each,
        # not cut at the 80-column console width
        assert len(log.lines) == 3
        assert log.lines[0].text.rstrip().endswith("┐")


async def test_h_scroll_keeps_a_wide_line_whole_and_scrolls_sideways(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "┌" + "─" * 198 + "┐\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        log = workspace._all_output
        assert str(workspace._scroll_button.label) == "H-scroll: Off"
        assert len(log.lines) > 1 and log.max_scroll_x == 0

        assert await pilot.click("#code-all-output-scroll")
        await pilot.pause(0.5)
        assert str(workspace._scroll_button.label) == "H-scroll: On"
        assert len(log.lines) == 1 and log.max_scroll_x > 0
        assert log.lines[0].text.rstrip().endswith("┐")
        # A line arriving now stays whole too
        workspace.combined.write("Orders", "x" * 300 + "\n")
        await pilot.pause(0.3)
        assert len(log.lines) == 2 and log.lines[1].text.rstrip().endswith("x")

        assert await pilot.click("#code-all-output-scroll")
        await pilot.pause(0.5)
        assert len(log.lines) > 2 and log.max_scroll_x == 0


async def test_follow_off_keeps_the_view_where_the_user_is_reading(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        for number in range(80):
            workspace.combined.write("Orders", f"line {number}\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.5)
        log = workspace._all_output
        assert str(workspace._follow_button.label) == "Follow: On"
        assert log.scroll_y == log.max_scroll_y > 0

        assert await pilot.click("#code-all-output-follow")
        await pilot.pause(0.3)
        assert str(workspace._follow_button.label) == "Follow: Off"
        log.scroll_to(y=10, animate=False)
        await pilot.pause(0.2)
        for number in range(80, 100):
            workspace.combined.write("Orders", f"line {number}\n")
        await pilot.pause(0.3)
        assert log.scroll_y == 10 and log.max_scroll_y > 10

        # Redrawing for the Timestamp button keeps the place too
        assert await pilot.click("#code-all-output-time")
        await pilot.pause(0.5)
        assert log.scroll_y == 10

        # Following again goes to the newest line, and new lines keep it there
        assert await pilot.click("#code-all-output-follow")
        await pilot.pause(0.5)
        assert str(workspace._follow_button.label) == "Follow: On"
        assert log.scroll_y == log.max_scroll_y
        workspace.combined.write("Orders", "newest\n")
        await pilot.pause(0.3)
        assert log.scroll_y == log.max_scroll_y


async def test_the_horizontal_bar_is_a_thin_line_that_still_drags(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "x" * 300 + "\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        assert await pilot.click("#code-all-output-scroll")
        await pilot.pause(0.5)
        log = workspace._all_output
        bar = log.horizontal_scrollbar
        assert bar.size.height == 1
        options = app.console.options.update(width=bar.size.width, height=1)
        segments = [segment for segment in app.console.render(bar.render(), options)
                    if segment.text.strip("\n")]
        assert segments and all(set(segment.text) == {"▄"} for segment in segments)
        assert sum(len(segment.text) for segment in segments) == bar.size.width
        # The thumb keeps its grab handler, so dragging still works
        assert any(segment.style.meta.get("@mouse.down") == "grab" for segment in segments)
        # The vertical bar is untouched
        assert log.vertical_scrollbar.renderer.__name__ == "ScrollBarRender"


def test_a_filter_shows_only_matching_lines_as_shown_and_keeps_the_rest():
    seen = []
    output = CombinedOutput(seen.append, clock=lambda: datetime(2026, 1, 1, 9, 8, 7, 654000))
    output.write("Orders", "paid 12\nfailed 13\n")
    output.write("Catalog", "paid 14\n")
    output.query = "PAID"
    assert [line.plain[13:] for line in output.lines] == ["[Orders] paid 12", "[Catalog] paid 14"]
    # The badge and the time are part of the line as shown
    output.query = "catalog"
    assert len(output.lines) == 1
    output.query = "09:08:07"
    assert len(output.lines) == 3
    # A new line that does not match is kept but not announced
    output.query = "paid"
    announced = len(seen)
    output.write("Orders", "failed 15\n")
    output.write("Orders", "paid 16\n")
    assert len(seen) == announced + 1
    output.query = ""
    assert len(output.lines) == 5
    output.query = "nothing like this"
    assert output.lines == [] and output.plain_text() == ""


async def test_the_filter_input_narrows_the_view_and_copy_all(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    copied = []
    monkeypatch.setattr(DebugPilotApp, "copy_to_clipboard",
                        lambda self, text: copied.append(text))
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.combined.write("Orders", "paid 1\nfailed 2\n")
        workspace.combined.write("Catalog", "paid 3\n")
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        log = workspace._all_output
        assert len(log.lines) == 2 + 1

        # Letters that are shortcuts elsewhere (a, o, t) type into the field
        assert await pilot.click("#code-all-output-filter")
        await pilot.press(*"paid")
        await pilot.pause(0.3)
        assert workspace._filter.value == "paid" and workspace._all_pane.display
        assert len(log.lines) == 2
        # A line that arrives while filtering is shown only if it matches
        workspace.combined.write("Orders", "failed 4\npaid 5\n")
        await pilot.pause(0.3)
        assert len(log.lines) == 3

        assert await pilot.click("#code-all-output-copy")
        await pilot.pause(0.3)
        assert copied[-1].count("\n") == 2 and "failed" not in copied[-1]

        workspace._filter.value = ""
        await pilot.pause(0.3)
        assert len(log.lines) == 5


async def test_copy_all_is_the_last_button_of_the_header(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.action_toggle_all_output()
        await pilot.pause(0.3)
        header = workspace._all_pane.query_one("#code-all-output-header")
        buttons = [button.id for button in header.query("Button")]
        assert buttons[-1] == "code-all-output-copy" and len(buttons) == 4
        assert workspace._copy_button.region.right <= workspace._filter.region.x


async def test_ctrl_f_goes_to_the_filter_when_all_output_is_open(monkeypatch, tmp_path):
    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        app.query_one("#code-projects", DataTable).focus()
        assert not workspace._all_pane.display
        await pilot.press("a")
        await pilot.pause(0.3)
        assert workspace._all_pane.display
        await pilot.press("ctrl+f")
        await pilot.pause(0.3)
        assert workspace._all_pane.display and app.focused is workspace._filter
        # Typing goes to the field, then Ctrl+F from the field keeps it focused
        await pilot.press("a", "b")
        await pilot.press("ctrl+f")
        await pilot.pause(0.2)
        assert workspace._filter.value == "ab" and app.focused is workspace._filter
        assert workspace._all_pane.display


def test_hiding_a_profile_filters_the_view_while_retaining_incoming_lines():
    seen = []
    output = CombinedOutput(seen.append, clock=lambda: datetime(2026, 1, 1, 9, 8, 7, 654000))
    output.write("Orders", "o1\n")
    output.write("Catalog", "c1\n")
    assert output.profiles == ("Orders", "Catalog")
    output.hidden_profiles.add("Orders")
    assert [line.plain for line in output.lines] == ["09:08:07.654 [Catalog] c1"]
    # Lines arriving while hidden are retained, not dropped.
    seen.clear()
    output.write("Orders", "o2\n")
    assert seen == []
    output.hidden_profiles.discard("Orders")
    assert [line.plain for line in output.lines] == [
        "09:08:07.654 [Orders] o1",
        "09:08:07.654 [Catalog] c1",
        "09:08:07.654 [Orders] o2",
    ]


async def test_clicking_a_profile_toggle_hides_and_restores_its_lines(monkeypatch, tmp_path):
    from debugpilot.tui.code_workspace import ProfileToggle

    app = two_profiles(monkeypatch, tmp_path)
    async with app.run_test(size=(160, 40)) as pilot:
        await pilot.click("#area-code")
        workspace = app.query_one(CodeWorkspace)
        workspace.action_toggle_all_output()
        workspace.combined.write("Alpha", "a1\n")
        workspace.combined.write("Beta", "b1\n")
        await pilot.pause(0.3)
        bar = workspace.query_one("#code-all-output-profiles")
        assert bar.display
        toggles = list(bar.query(ProfileToggle))
        assert [toggle.profile for toggle in toggles] == ["Alpha", "Beta"]
        assert len(workspace._all_output.lines) == 2

        await pilot.click(toggles[0])
        await pilot.pause(0.3)
        assert "Alpha" in workspace.combined.hidden_profiles
        assert len(workspace._all_output.lines) == 1
        assert "1 hidden" in str(workspace._all_pane.border_title)

        await pilot.click(toggles[0])
        await pilot.pause(0.3)
        assert "Alpha" not in workspace.combined.hidden_profiles
        assert len(workspace._all_output.lines) == 2
        assert "hidden" not in str(workspace._all_pane.border_title)
