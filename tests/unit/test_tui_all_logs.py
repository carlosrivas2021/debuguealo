"""The pinned "All logs" row streams every running container, labeled and colored per project."""

import asyncio

from test_tui_grouping import Docker, item, ready, select_key, until
from textual.widgets import DataTable, Input

from debugpilot.core.engine import DebugPilotEngine
from debugpilot.core.models import LogEntry
from debugpilot.storage.config import Settings
from debugpilot.tui.all_logs_row import AllLogsRow
from debugpilot.tui.app import DebugPilotApp
from debugpilot.tui.log_viewer import LogViewer, source_style

ALL = "all-logs:"
RUNNING = {
    "catalog/api", "catalog/worker", "gateway/api", "gateway/worker",
    "orders/api", "orders/worker", "standalone/standalone",
}


class LoggingDocker(Docker):
    async def stream_logs(self, name, **_options):
        self.opened.append(name)
        try:
            yield LogEntry(text=f"hello from {name}")
            await asyncio.Event().wait()
        finally:
            self.closed.append(name)


def make_app(docker):
    return DebugPilotApp(DebugPilotEngine(Settings(), docker=docker), refresh_interval=0.05)


def sources(app):
    return {entry.source for entry in app.query_one(LogViewer).buffer.entries()}


async def open_all_logs(app, pilot):
    await until(pilot, lambda: ready(app))
    # Under load the first click can come before the layout settles and land elsewhere;
    # pilot.click says whether it reached the row.
    for _ in range(50):
        if await pilot.click("#all-logs"):
            break
        await pilot.pause(0.05)
    await until(pilot, lambda: app._selection_key == ALL)


async def test_the_pinned_row_merges_every_running_container():
    docker = LoggingDocker()
    docker.inventory.append(item("old-job", "orders", "job", state="exited"))
    app = make_app(docker)
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: ready(app))
        # Focusing the list at startup never opens it; only choosing it does.
        assert app._selection_key != ALL and not docker.opened
        row = app.query_one("#all-logs", AllLogsRow)
        await until(pilot, lambda: row.text == "≡ All logs 7/8")
        await open_all_logs(app, pilot)
        # The list's cursor hides while the pinned row is the selection.
        assert not app.query_one("#launch-profiles", DataTable).show_cursor
        # It opens the logs straight away; no overview or details in between.
        assert app.query_one("#logs-panel").display
        await until(pilot, lambda: sources(app) == RUNNING)
        texts = {entry.text for entry in app.query_one(LogViewer).buffer.entries()}
        assert "hello from orders-api" in texts  # The label is not glued into the text.
        assert "old-job" not in docker.opened  # Only running containers.


async def test_containers_join_and_leave_without_restarting_the_others():
    docker = LoggingDocker()
    app = make_app(docker)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_all_logs(app, pilot)
        viewer = app.query_one(LogViewer)
        await until(pilot, lambda: sources(app) == RUNNING)
        docker.inventory.append(item("billing-api", "billing", "api"))
        await until(pilot, lambda: "billing/api" in sources(app))
        docker.inventory = [entry for entry in docker.inventory if entry.id != "gateway-api"]
        await until(pilot, lambda: "gateway-api" in docker.closed)
        await pilot.pause(0.2)
        # Nobody else was reopened or closed, and nothing already shown was cleared.
        assert docker.opened.count("orders-api") == 1
        assert docker.closed == ["gateway-api"]
        assert len(viewer.buffer.entries()) == len(RUNNING) + 1


async def test_shift_l_opens_all_logs_from_the_list():
    docker = LoggingDocker()
    app = make_app(docker)
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: ready(app))
        select_key(app, "project:orders")
        await until(pilot, lambda: app.selected_project == "orders")
        await pilot.press("L")
        await until(pilot, lambda: app._selection_key == ALL)
        await until(pilot, lambda: sources(app) == RUNNING)
        # Down returns to the list and its row, even after a refresh rebuilt the list;
        # the All logs streams close.
        app._show_inventory(list(app._inventory.values()), force=True)
        await pilot.pause()
        await pilot.press("down")
        await until(pilot, lambda: app.selected_project == "orders")
        assert app.query_one("#launch-profiles", DataTable).show_cursor
        await until(pilot, lambda: sorted(docker.closed) == sorted(docker.opened))


async def test_a_list_filter_never_hides_the_pinned_row():
    app = make_app(LoggingDocker())
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: ready(app))
        app.query_one("#containers-filter", Input).value = "orders"
        await pilot.pause(0.2)
        assert app.query_one("#all-logs").display


async def test_labels_are_colored_per_project_and_the_filter_matches_them():
    assert source_style("orders/api") == source_style("orders/worker")
    assert source_style("orders/api") == source_style("orders/api")  # No per-run randomness.
    app = make_app(LoggingDocker())
    async with app.run_test(size=(120, 40)) as pilot:
        await open_all_logs(app, pilot)
        viewer = app.query_one(LogViewer)
        await until(pilot, lambda: sources(app) == RUNNING)
        viewer.flush()
        message = viewer.query_one(DataTable).get_row_at(0)[3]
        label = next(entry.source for entry in viewer.visible_entries)
        assert message.plain.startswith(f"[{label}] ")
        assert any(span.style == source_style(label) for span in message.spans)
        viewer.query_one("#filter-logs", Input).value = "orders/"
        await pilot.pause(0.3)
        assert {entry.source for entry in viewer.visible_entries} == {"orders/api", "orders/worker"}


async def test_resizing_keeps_all_logs_selected():
    docker = LoggingDocker()
    app = make_app(docker)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_all_logs(app, pilot)
        await until(pilot, lambda: sources(app) == RUNNING)
        await pilot.resize_terminal(100, 36)
        await pilot.pause(0.3)
        assert app._selection_key == ALL and app.selected_project is None
        assert docker.closed == []


async def test_esc_returns_to_the_list_row_like_down():
    docker = LoggingDocker()
    app = make_app(docker)
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: ready(app))
        select_key(app, "project:orders")
        await until(pilot, lambda: app.selected_project == "orders")
        await pilot.press("L")
        await until(pilot, lambda: app._selection_key == ALL)
        # A rebuilt list can leave its hidden cursor on another row.
        table = app.query_one("#launch-profiles", DataTable)
        with table.prevent(DataTable.RowHighlighted):
            table.move_cursor(row=0)
        assert table.ordered_rows[0].key.value != "project:orders"
        await pilot.press("escape")
        await until(pilot, lambda: app.selected_project == "orders")
        assert app.query_one("#launch-profiles", DataTable).has_focus


def project_toggles(app):
    from debugpilot.tui.log_viewer import ProjectToggle

    return {toggle.project: toggle for toggle in app.query(ProjectToggle)}


def visible_sources(app):
    viewer = app.query_one(LogViewer)
    viewer._dirty = True
    viewer.flush()
    return {entry.source for entry in viewer.visible_entries}


async def test_hiding_a_noisy_project_keeps_the_others_streaming():
    docker = LoggingDocker()
    app = make_app(docker)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_all_logs(app, pilot)
        await until(pilot, lambda: sources(app) == RUNNING)
        await until(pilot, lambda: set(project_toggles(app)) == {
            "catalog", "gateway", "orders", "standalone"})
        assert app.query_one("#log-projects").display
        # One touch hides it; its lines are still retained and its stream stays open.
        await pilot.click(project_toggles(app)["orders"])
        await pilot.pause()
        assert visible_sources(app) == RUNNING - {"orders/api", "orders/worker"}
        assert sources(app) == RUNNING and docker.closed == []
        assert "1 project hidden" in str(app.query_one(".log-status").render())
        # The keyboard toggles it back.
        project_toggles(app)["orders"].focus()
        await pilot.press("enter")
        await pilot.pause()
        assert visible_sources(app) == RUNNING


async def test_a_hidden_project_stays_hidden_when_all_logs_opens_again():
    docker = LoggingDocker()
    app = make_app(docker)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_all_logs(app, pilot)
        await until(pilot, lambda: "gateway" in project_toggles(app))
        await pilot.click(project_toggles(app)["gateway"])
        await pilot.pause()
        # Other views have no projects bar; Esc leaves even with a toggle focused.
        await pilot.press("escape")
        await until(pilot, lambda: app._selection_key != ALL)
        await until(pilot, lambda: not app.query_one("#log-projects").display)
        await pilot.press("L")
        await until(pilot, lambda: sources(app) == RUNNING)
        assert not project_toggles(app)["gateway"].shown
        assert visible_sources(app) == RUNNING - {"gateway/api", "gateway/worker"}
