"""Ctrl+F in Code searches the run output or the debug output, most recent match first."""

from test_code_run_ui import setup_app
from test_tui_grouping import until
from textual.app import App
from textual.widgets import DataTable, Input, Static

from debugpilot.tui.output_search import MATCH_STYLE, SearchableLog, find_matches

SCRIPT = (
    "for i in range(120): print(f'line {i}' + (' beta' if i in (10, 100) else ''), flush=True)"
)


def status(app):
    return str(app.query_one("#code-search-status", Static).render())


def highlighted(text):
    return [text.plain[span.start:span.end] for span in text.spans if span.style == MATCH_STYLE]


def test_matches_are_case_insensitive_and_every_occurrence_counts():
    assert find_matches(["Beta beta", "alpha", "BETA"], "beta") == [
        (0, 0, 4), (0, 5, 9), (2, 0, 4)]
    assert find_matches(["anything"], "") == []


async def test_ctrl_f_searches_the_run_output_most_recent_first(monkeypatch, tmp_path):
    app = setup_app(monkeypatch, tmp_path, SCRIPT)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.click("#area-code")
        await pilot.press("f5")
        await until(pilot, lambda: "Exited: 0" in str(app.query_one("#code-run-state").render()))
        pane = app.query_one("#code-terminal")
        pane.focus()
        await pilot.press("ctrl+f")
        search = app.query_one("#code-search-input", Input)
        assert search.has_focus
        await pilot.press(*"beta")
        await pilot.pause()
        assert status(app) == "2 of 2"
        assert "line 100 beta" in pane.render().plain
        assert highlighted(pane.render()) == ["beta"]
        # Enter (or Up) goes to an older match, scrolling back to it; Down to a newer one.
        await pilot.press("enter")
        await pilot.pause()
        assert status(app) == "1 of 2" and pane._scroll > 0
        assert "line 10 beta" in pane.render().plain
        await pilot.press("down")
        await pilot.pause()
        assert status(app) == "2 of 2"
        await pilot.press("x")
        await pilot.pause()
        assert status(app) == "No matches" and highlighted(pane.render()) == []
        # Esc closes the search and returns to the live output.
        await pilot.press("escape")
        await pilot.pause()
        assert not app.query_one("#code-search").display
        assert pane._scroll == 0 and pane.has_focus


async def test_ctrl_f_from_the_profiles_opens_the_search_too(monkeypatch, tmp_path):
    app = setup_app(monkeypatch, tmp_path, SCRIPT)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.click("#area-code")
        await pilot.press("f5")
        await until(pilot, lambda: "Exited: 0" in str(app.query_one("#code-run-state").render()))
        app.query_one("#code-projects", DataTable).focus()
        await pilot.press("ctrl+f")
        assert app.query_one("#code-search-input", Input).has_focus


async def test_ctrl_f_without_output_says_so(monkeypatch, tmp_path):
    app = setup_app(monkeypatch, tmp_path, SCRIPT)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.click("#area-code")
        app.query_one("#code-projects", DataTable).focus()
        await pilot.press("ctrl+f")
        await pilot.pause()
        assert not app.query_one("#code-search").display
        assert "No output to search yet." in [n.message for n in app._notifications]


class LogApp(App):
    def compose(self):
        yield SearchableLog(id="log")


async def test_the_debug_output_scrolls_to_and_marks_a_match():
    app = LogApp()
    async with app.run_test(size=(60, 10)) as pilot:
        log = app.query_one(SearchableLog)
        for i in range(50):
            log.write(f"out {i}" + (" beta" if i == 5 else ""))
        await pilot.pause()
        matches = find_matches(log.search_lines(), "beta")
        assert matches == [(5, 6, 10)]
        log.show_match(matches[0])
        await pilot.pause()
        row = 5 - round(log.scroll_offset.y)
        assert 0 <= row < log.size.height
        strip = log.render_line(row)
        marked = [seg.text for seg in strip
                  if seg.style and seg.style.bgcolor == MATCH_STYLE.bgcolor]
        assert marked == ["beta"]
