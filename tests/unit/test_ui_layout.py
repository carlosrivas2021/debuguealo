"""UI layout preferences persist panel heights and hidden All-logs projects across sessions."""

import pytest
from test_code_debug_ui import debug_app
from test_code_profiles_pane import open_code
from test_tui_central_terminal import central_app
from test_tui_grouping import until
from textual.widgets import DataTable

from debugpilot.core.exceptions import ConfigurationError
from debugpilot.storage.ui_layout import LayoutState, LayoutStore
from debugpilot.tui.log_viewer import LogViewer, ProjectToggle


def test_layout_store_defaults_roundtrip_and_rejects_corrupt_files(tmp_path):
    store = LayoutStore(tmp_path / "layout.json")
    assert store.load() == LayoutState()

    saved = store.update(
        host_terminal_rows=14,
        code_profile_rows=9,
        code_bottom_rows=16,
        hidden_log_projects=("orders", "payments"),
    )
    assert saved == LayoutState(
        host_terminal_rows=14,
        code_profile_rows=9,
        code_bottom_rows=16,
        hidden_log_projects=("orders", "payments"),
    )
    assert store.load() == saved

    # Updating one field keeps the others intact.
    assert store.update(code_profile_rows=11) == LayoutState(
        host_terminal_rows=14,
        code_profile_rows=11,
        code_bottom_rows=16,
        hidden_log_projects=("orders", "payments"),
    )

    # Corrupt JSON raises ConfigurationError and is never overwritten.
    store.path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        store.load()
    with pytest.raises(ConfigurationError):
        store.save(LayoutState())
    assert store.path.read_text(encoding="utf-8") == "{not json"


@pytest.mark.asyncio
async def test_host_terminal_height_persists_across_sessions(tmp_path, monkeypatch):
    first, second = tmp_path / "s1", tmp_path / "s2"
    first.mkdir()
    second.mkdir()
    app, *_ = central_app(first, monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        table = app.query_one("#launch-profiles", DataTable)
        await until(pilot, lambda: table.row_count > 0)
        table.focus()
        await pilot.press("t")
        await until(pilot, lambda: app.query_one("#host-terminal").display)
        table.focus()
        await pilot.pause()
        for _ in range(4):
            await pilot.press("alt+up")
        await pilot.pause()
        chosen = app.query_one("#terminal-pane").region.height

    assert LayoutStore().load().host_terminal_rows == chosen

    app2, *_ = central_app(second, monkeypatch)
    async with app2.run_test(size=(120, 40)) as pilot:
        table = app2.query_one("#launch-profiles", DataTable)
        await until(pilot, lambda: table.row_count > 0)
        table.focus()
        await pilot.press("t")
        await until(pilot, lambda: app2.query_one("#host-terminal").display)
        await pilot.pause()
        assert app2.query_one("#terminal-pane").region.height == chosen


@pytest.mark.asyncio
async def test_code_panel_heights_persist_across_sessions(monkeypatch, tmp_path):
    first, second = tmp_path / "s1", tmp_path / "s2"
    first.mkdir()
    second.mkdir()
    app, _, _ = debug_app(monkeypatch, first)
    async with app.run_test(size=(140, 45)) as pilot:
        await open_code(pilot, app)
        await pilot.press("alt+down", "alt+down")
        await pilot.pause()
        profile_rows = app.query_one("#code-projects").region.height
        await pilot.mouse_down("#code-bottom-splitter")
        await pilot.hover("#code-bottom-splitter", offset=(2, -5))
        await pilot.mouse_up("#code-bottom-splitter")
        await pilot.pause()
        bottom_rows = app.query_one("#code-bottom").region.height

    saved = LayoutStore().load()
    assert saved.code_profile_rows == profile_rows
    assert saved.code_bottom_rows == bottom_rows

    app2, _, _ = debug_app(monkeypatch, second)
    async with app2.run_test(size=(140, 45)) as pilot:
        await open_code(pilot, app2)
        await pilot.pause()
        assert app2.query_one("#code-projects").region.height == profile_rows
        assert app2.query_one("#code-bottom").region.height == bottom_rows


@pytest.mark.asyncio
async def test_hidden_log_projects_persist_across_sessions(tmp_path, monkeypatch):
    first, second = tmp_path / "s1", tmp_path / "s2"
    first.mkdir()
    second.mkdir()
    app, *_ = central_app(first, monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#logs-panel").display = True
        viewer = app.query_one(LogViewer)
        viewer.show_projects(("orders", "billing"))
        await until(pilot, lambda: len(list(viewer.query(ProjectToggle))) == 2)
        toggles = list(viewer.query(ProjectToggle))
        await pilot.click(toggles[0])
        await pilot.pause()
        assert "orders" in viewer.hidden_projects

    assert LayoutStore().load().hidden_log_projects == ("orders",)

    app2, *_ = central_app(second, monkeypatch)
    async with app2.run_test(size=(120, 40)) as pilot:
        viewer2 = app2.query_one(LogViewer)
        assert "orders" in viewer2.hidden_projects
