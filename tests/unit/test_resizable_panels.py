"""The host terminal and Code's bottom panel take more or fewer rows on request."""

import pytest
from test_code_debug_ui import debug_app
from test_code_profiles_pane import open_code
from test_tui_central_terminal import central_app
from test_tui_grouping import until
from textual.widgets import DataTable


def height(app, selector):
    return app.query_one(selector).region.height


async def open_host_terminal(app, pilot):
    table = app.query_one("#launch-profiles", DataTable)
    await until(pilot, lambda: table.row_count > 0)
    table.focus()
    await pilot.press("t")
    await until(pilot, lambda: app.query_one("#host-terminal").display)
    table.focus()
    await pilot.pause()


async def drag(pilot, selector, rows):
    await pilot.mouse_down(selector)
    await pilot.hover(selector, offset=(2, rows))
    await pilot.mouse_up(selector)
    await pilot.pause()


@pytest.mark.asyncio
async def test_dragging_the_host_terminal_splitter_gives_it_rows(tmp_path, monkeypatch):
    app, *_ = central_app(tmp_path, monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_host_terminal(app, pilot)
        start = height(app, "#host-terminal")
        await drag(pilot, "#host-terminal-splitter", -5)
        assert height(app, "#host-terminal") == start + 5
        await drag(pilot, "#host-terminal-splitter", 3)
        assert height(app, "#host-terminal") == start + 2
        # Dragging resizes; it never selects the handle's characters.
        assert not app.screen.selections


@pytest.mark.asyncio
async def test_alt_arrows_resize_the_host_terminal_within_bounds(tmp_path, monkeypatch):
    app, *_ = central_app(tmp_path, monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_host_terminal(app, pilot)
        start = height(app, "#host-terminal")
        await pilot.press("alt+up")
        await pilot.pause()
        assert height(app, "#host-terminal") == start + 1
        for _ in range(60):
            await pilot.press("alt+down")
        await pilot.pause()
        # The shell always keeps rows to type in.
        assert height(app, "#terminal-pane") >= 4
        for _ in range(60):
            await pilot.press("alt+up")
        await pilot.pause()
        # The panel above always keeps rows of its own.
        right = app.query_one("#right-panel").region
        assert app.query_one("#host-terminal").region.y - right.y >= 6
        # Minimizing still collapses it to its title bar, and restoring keeps the size.
        tall = height(app, "#host-terminal")
        await pilot.press("t")
        await pilot.pause()
        assert height(app, "#host-terminal") == 2
        await pilot.press("t")
        await pilot.pause()
        assert height(app, "#host-terminal") == tall


@pytest.mark.asyncio
async def test_dragging_codes_bottom_splitter_resizes_the_terminal(monkeypatch, tmp_path):
    app, _, _ = debug_app(monkeypatch, tmp_path)
    async with app.run_test(size=(140, 45)) as pilot:
        await open_code(pilot, app)
        start = height(app, "#code-bottom")
        await drag(pilot, "#code-bottom-splitter", -6)
        assert height(app, "#code-bottom") == start + 6
        for _ in range(15):
            await drag(pilot, "#code-bottom-splitter", 4)
        # The terminal keeps rows to type in; the editor keeps rows of its own.
        assert height(app, "#code-bottom") >= 4
        for _ in range(15):
            await drag(pilot, "#code-bottom-splitter", -4)
        assert height(app, "#source-editor-row") >= 6
