"""Test cửa sổ Giám sát với database giả."""

import datetime as dt
import time

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFontMetrics, QValidator
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu, QScrollArea

from fake import FakeDatabase
from ssql.config import Profile, Settings
from ssql.core import units
from ssql.db.backend import DbError
from ssql.ui.charts import HourMap, Series, Tile, TimeChart, nice_top
from ssql.ui.monitor import PAGES, storage
from ssql.ui.monitor import window as monitor_window
from ssql.ui.monitor.base import session_actions
from ssql.ui.monitor.storage import GrowthDialog, NewFileDialog, ResizeDialog, SizeBox
from ssql.ui.table import Column, DataTable, shown

from conftest import cut_cells, discard, squeezed

NAMES = [page.name for page in PAGES]


@pytest.fixture
def monitor(window, wait):
    opened = window.open_monitor()
    settle(opened, wait)
    return opened


def settle(monitor, wait):
    wait(lambda: monitor.me and monitor.page.loaded_at and not monitor.busy)


def visit(monitor, wait, name, about=None):
    page = monitor.show_page(name, about)
    wait(lambda: page.loaded_at and not monitor.busy)
    return page


def choose_row(page, wait, monitor, sid):
    assert page.table.select(lambda row: row["sid"] == sid)
    wait(lambda: not page.details._soon.isActive() and not monitor.busy)


def answers(monkeypatch, *replies):
    """Trả lời lần lượt các câu hỏi; trả về danh sách những gì đã được hỏi."""
    asked, left = [], list(replies)

    def choose(parent, title, text, choices, detail="", careful=False):
        asked.append((title, text, detail, careful))
        return left.pop(0)

    monkeypatch.setattr(monitor_window, "choose", choose)
    return asked


@pytest.fixture
def complaints(monkeypatch):
    shown_errors = []
    monkeypatch.setattr(monitor_window, "show_error", lambda parent, title, error: shown_errors.append(str(error)))
    return shown_errors


# --- Mở, chuyển trang

@pytest.mark.parametrize("name", NAMES)
def test_every_page_opens(monitor, wait, name):
    page = visit(monitor, wait, name)
    assert monitor.banner.isHidden(), monitor.banner.text()
    assert not page.paused and "giây" in monitor.status.text()
    assert squeezed(monitor) == [] and cut_cells(page) == []
    assert monitor.heading.text() == page.title


def test_only_one_monitor_window(window, monitor, wait):
    window.new_sql()
    assert window.open_monitor("locks") is monitor and window.current is monitor
    assert monitor.page.name == "locks" and window.tabs.count() == 2


def test_menu_opens_each_page(window, wait):
    menu = next(action.menu() for action in window.menu.actions() if action.text() == "Giám sát")
    titles = [action.text() for action in menu.actions() if action.text()]
    assert titles[1:] == [page.title for page in PAGES]
    next(action for action in menu.actions() if action.text() == "Tablespace").trigger()
    settle(window.current, wait)
    assert window.current.page.name == "tablespaces"


def test_editor_menu_items_do_nothing_here(window, monitor):
    edit = next(action.menu() for action in window.menu.actions() if action.text() == "Sửa")
    for action in edit.actions():
        action.trigger()
    assert not window.run_action.isEnabled() and not window.save_action.isEnabled() and not window.plan_action.isEnabled()
    assert window.close_action.isEnabled()


def test_monitor_without_a_connection(app, wait):
    from ssql.ui.main import MainWindow
    from ssql.ui.workspace import Workspace

    database = FakeDatabase()
    workspace = Workspace(Settings(), database)
    main = MainWindow(workspace)
    monitor = main.open_monitor()
    assert "Chưa kết nối" in monitor.status.text()
    monitor.reload()
    workspace.connect(Profile(user="apps", host="h", target="T"), "x", lambda: None, lambda error: pytest.fail(str(error)))
    settle(monitor, wait)
    assert monitor.page.tiles["cpu"].value.text() == "–"        # mới đọc một lần
    workspace.disconnect()
    main.close()
    discard(main)


# --- Phiên của cửa sổ giám sát

def test_own_session_is_closed_with_the_window(window, monitor, database, wait):
    assert database.open_connections == 3
    window.close_tab(window.tabs.indexOf(monitor))
    wait(lambda: database.open_connections == 2)


def test_queries_never_write(monitor, database, wait):
    database.log.clear()
    for name in NAMES:
        page = visit(monitor, wait, name)
        page.loaded_at and monitor.refresh()
        wait(lambda: not monitor.busy)
    assert database.log and all(sql.lstrip().lower().startswith("select") for sql in database.log)
    assert database.commits == database.rollbacks == 0 and database.monitor.commands == []


def test_disconnect_and_connect_again(window, monitor, wait):
    first = monitor.page
    window.workspace.disconnect()
    assert "Chưa kết nối" in monitor.status.text() and monitor.me is None
    window.workspace.connect(Profile(user="apps", host="h", target="T"), "x", lambda: None, lambda error: pytest.fail(str(error)))
    settle(monitor, wait)
    assert monitor.page is not first and monitor.page.loaded_at


def test_lost_session_is_reopened_quietly(window, monitor, database, wait, monkeypatch):
    lost = []
    window.workspace.lost.connect(lost.append)
    monitor._opened_at -= 60
    session, page = monitor._session, monitor.page
    session.submit(lambda connection: (_ for _ in ()).throw(DbError("DPY-4011: the database or network closed the connection")))
    wait(lambda: monitor._session not in (None, session))
    settle(monitor, wait)
    assert lost == [] and monitor.page is not page and monitor.banner.isHidden()


def test_session_that_dies_at_once_is_not_reopened_forever(monitor, database, wait):
    logins = database.logins
    monitor._session.submit(lambda connection: (_ for _ in ()).throw(DbError("DPY-4011: the database or network closed the connection")),
                            None, monitor.show_failure, monitor)
    wait(lambda: monitor._session is None)
    assert not monitor.reconnect_button.isHidden() and database.logins == logins
    monitor.reload()        # người dùng bấm Tải lại
    settle(monitor, wait)
    assert database.logins == logins + 1 and monitor.banner.isHidden()


def test_monitor_that_cannot_open_a_session(window, database, wait):
    database.fail_connect = DbError("ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit")
    monitor = window.open_monitor()
    wait(lambda: not monitor.banner.isHidden())
    assert "ORA-02391" in monitor.banner.text() and not monitor.reconnect_button.isHidden()
    database.fail_connect = None
    monitor.reconnect_button.click()
    settle(monitor, wait)
    assert monitor.banner.isHidden()


# --- Quyền

def test_missing_rights_are_explained(monitor, database, wait):
    database.monitor.denied = {"v$session"}
    page = visit(monitor, wait, "locks") if False else monitor.show_page("sessions")
    wait(lambda: page.paused)
    assert "chưa được xem" in monitor.banner.text() and "grant select_catalog_role to APPS" in monitor.banner.text()
    monitor.copy_button.click()
    assert QApplication.clipboard().text() == "grant select_catalog_role to APPS;"
    monitor._tick()
    assert not monitor.busy         # lỗi rồi thì thôi tự tải
    database.monitor.denied = set()
    monitor.reload()
    wait(lambda: page.loaded_at)
    assert monitor.banner.isHidden()


def test_banner_belongs_to_its_page(monitor, database, wait):
    database.monitor.denied = {"v$diag_alert_ext"}
    page = monitor.show_page("alert_log")
    wait(lambda: page.paused)
    visit(monitor, wait, "sessions")
    assert monitor.banner.isHidden()


# --- Tự tải lại

def test_automatic_refresh(monitor, wait):
    page = visit(monitor, wait, "sessions")
    before = page.loaded_at
    monitor._tick()
    assert not page.loading
    page.loaded_at -= 11
    monitor._tick()
    assert page.loading
    wait(lambda: page.loaded_at > before)


def test_no_refresh_while_hidden_or_switched_off(window, monitor, wait):
    page = visit(monitor, wait, "sessions")
    page.loaded_at -= 1000
    window.new_sql()
    monitor._tick()
    assert not page.loading
    window.tabs.setCurrentWidget(monitor)
    monitor.interval.setCurrentIndex(monitor.interval.findData(0))
    monitor._interval_changed()
    monitor._tick()
    assert not page.loading


def test_interval_is_remembered(window, monitor, wait):
    visit(monitor, wait, "sessions")
    monitor.interval.setCurrentIndex(monitor.interval.findData(60))
    monitor.interval.activated.emit(0)
    visit(monitor, wait, "locks")
    assert monitor.interval.currentData() == 10
    window.close_tab(window.tabs.indexOf(monitor))
    again = window.open_monitor("sessions")
    assert again.interval.currentData() == 60


def test_f5_reloads(window, monitor, wait):
    page = visit(monitor, wait, "parameters")
    before = page.loaded_at
    window.activateWindow()
    page.table.setFocus()
    QTest.keyClick(page.table, Qt.Key.Key_F5)
    wait(lambda: page.loaded_at > before)


def test_changing_a_choice_while_loading_reads_again(monitor, database, wait):
    page = visit(monitor, wait, "top_sql")
    database.log.clear()
    monitor.refresh()
    page.order.setCurrentIndex(page.order.findData("cpu"))
    page.order.activated.emit(0)
    wait(lambda: not page.loading and not monitor.busy)
    orders = [sql.split("order by ")[1].split()[0] for sql in database.log if "v$sqlstats" in sql]
    assert orders == ["r.elapsed", "r.cpu"]


def test_stop_button(window, monitor, database, wait, monkeypatch):
    page = visit(monitor, wait, "alert_log")
    monkeypatch.setattr(page, "job", lambda: lambda connection: connection.cursor().execute("select cham from dual"))
    monitor.refresh()
    wait(lambda: window.stop_action.isEnabled())
    time.sleep(.05)
    window.stop_action.trigger()
    wait(lambda: page.paused)
    assert "Đã dừng" in monitor.banner.text()
    database.open_cursors -= 1      # con trỏ của câu test tự viết


# --- Tổng quan

def test_overview_shows_rates_after_two_readings(monitor, wait):
    page = monitor.page
    assert page.next_wait() == 2 and page.tiles["cpu"].value.text() == "–"
    monitor.refresh()
    wait(lambda: page.cpu.points)
    assert page.tiles["cpu"].value.text().endswith("%") and page.next_wait() is None
    assert page.disk.points[-1][1]["read"] > 0 and page.tiles["processes"].value.text() == "412"
    assert "trúng" in page.tiles["sga"].note.text()


def test_overview_findings_lead_to_the_page(monitor, wait):
    page = monitor.page
    texts = [finding.text for finding in page._findings]
    assert any("APPS_TS_TX_DATA" in text for text in texts) and any("chờ khóa" in text for text in texts)
    monitor.show_page("tablespaces", "APPS_TS_TX_DATA")
    wait(lambda: monitor.page.loaded_at and not monitor.busy)
    assert monitor.page.table.current()["name"] == "APPS_TS_TX_DATA"


def test_memory_of_the_processes_is_the_same_on_both_pages(monitor, wait):
    shown_here = monitor.page.tiles["pga"].value.text()
    assert shown_here.endswith("MB") and visit(monitor, wait, "processes").total.text() == f"PGA đã cấp: {shown_here}"


def test_overview_after_a_database_restart(monitor, database, wait):
    page = monitor.page
    monitor.refresh()
    wait(lambda: len(page.cpu.points) == 1)
    database.monitor._started = time.monotonic() + 100      # các bộ đếm quay về gần 0
    monitor.refresh()
    wait(lambda: len(page.cpu.points) == 2)
    assert page.cpu.points[-1][1]["cpu"] is None and page.commits.points[-1][1]["rate"] is None


# --- Phiên

def test_session_list_and_filters(monitor, wait):
    page = visit(monitor, wait, "sessions")
    assert page.table.proxy.rowCount() == 31 and "31 / 39" in page.count.text()
    page.view.setCurrentIndex(1)
    assert {row["status"] for row in page.table.visible_rows()} == {"ACTIVE"}
    page.view.setCurrentIndex(2)
    assert {row["sid"] for row in page.table.visible_rows()} == {902, 511}
    page.view.setCurrentIndex(0)
    page.background.setChecked(True)
    assert page.table.proxy.rowCount() == 39
    page.search.setText("frmweb kho.hn")
    assert [row["sid"] for row in page.table.visible_rows()] == [418]


def test_session_details(monitor, wait):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 733)
    text = page.details.widget(0)
    assert "xla_ae_lines" in text.editor.text() and "chạy 1.240 lần" in text.facts.text()
    for index, expected in ((1, None), (2, 2), (3, 2), (4, 5), (5, 2)):
        page.details.setCurrentIndex(index)
        wait(lambda: not monitor.busy and page.details._sections[index].fresh)
        if expected:
            holder = page.details.widget(index)
            table = holder if isinstance(holder, DataTable) else holder.findChild(DataTable)
            assert table.proxy.rowCount() == expected
    page.details.setCurrentIndex(1)
    assert "INDEX RANGE SCAN" in page.details.widget(1).toPlainText()


def test_details_of_an_idle_session_show_the_last_statement(monitor, wait):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 418)
    assert "Câu gần nhất" in page.details.widget(0).facts.text()
    assert "fnd_concurrent" in page.details.widget(0).editor.text()


def test_details_follow_quick_moves(monitor, database, wait):
    page = visit(monitor, wait, "sessions")
    database.log.clear()
    for sid in (902, 733, 640, 276):
        page.table.select(lambda row, sid=sid: row["sid"] == sid)
    wait(lambda: not page.details._soon.isActive() and not monitor.busy)
    assert sum("sql_fulltext" in sql for sql in database.log) == 1     # chỉ đọc dòng dừng lại cuối cùng
    assert "oe_order_headers_all" in page.details.widget(0).editor.text()


def test_refresh_keeps_the_selection(monitor, wait):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 640)
    monitor.refresh()
    wait(lambda: not page.loading and not monitor.busy)
    assert page.table.current()["sid"] == 640


def test_look_for_a_session(monitor, database, wait):
    page = visit(monitor, wait, "sessions")
    page.search.setText("không có dòng này")
    monitor.show_page("sessions", 511)
    assert page.table.current()["sid"] == 511 and page.search.text() == ""
    database.monitor.sessions.append(database.monitor.sessions[0] | {"sid": 77})
    monitor.show_page("sessions", 77)       # chưa có trong danh sách thì phải đọc lại
    wait(lambda: (page.table.current() or {}).get("sid") == 77)


def test_open_sql_in_a_new_window(window, monitor, wait):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 276)
    page.details.widget(0).open_button.click()
    wait(lambda: window.current is not monitor)
    assert window.current.title == "7ws837zynp1zv" and "oe_order_headers_all" in window.current.editor.text()


def test_open_sql_that_left_memory(window, monitor, wait):
    monitor.open_sql({"sql_id": "khong_con_nua", "child": 0})
    wait(lambda: not monitor.banner.isHidden())
    assert "không còn trong bộ nhớ" in monitor.banner.text() and window.tabs.count() == 1


# --- Ngắt phiên

def test_kill_a_session(monitor, database, wait, monkeypatch):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 418)
    asked = answers(monkeypatch, 0)
    connections = database.open_connections
    page.kill_button.click()
    wait(lambda: not monitor.running and not monitor.busy)
    assert database.monitor.commands == ["alter system kill session '418,3307' immediate"]
    title, text, detail, careful = asked[0]
    assert "418,3307" in text and careful and "ebs-uat-app" in detail and "alter system kill session" in detail
    assert "Đã ngắt phiên 418,3307" in monitor.banner.text()
    assert not any(row["sid"] == 418 for row in page.table.model_.rows)
    wait(lambda: database.open_connections == connections)      # phiên chạy lệnh đã đóng
    monitor.hide_button.click()
    assert monitor.banner.isHidden()


def test_kill_needs_a_yes(monitor, database, wait, monkeypatch):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 418)
    answers(monkeypatch, -1)
    page.kill_button.click()
    assert database.monitor.commands == [] and not monitor.running


def test_kill_on_production_asks_twice(window, monitor, database, wait, monkeypatch):
    window.workspace.profile.environment = "PROD"
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 418)
    asked = answers(monkeypatch, 0, -1)
    page.kill_button.click()
    assert database.monitor.commands == [] and "PROD" in asked[1][1] and asked[1][3]


@pytest.mark.parametrize("sid", [1, 1999])
def test_background_and_own_sessions_cannot_be_killed(monitor, database, wait, sid):
    database.monitor.sessions.append(database.monitor.sessions[0] | {"sid": 1999, "machine": "may-cua-toi", "process": "4242"})
    page = visit(monitor, wait, "sessions")
    page.background.setChecked(True)
    choose_row(page, wait, monitor, sid)
    assert not page.kill_button.isEnabled()
    monitor.kill(page.table.current())
    assert database.monitor.commands == []


def test_read_only_connection_blocks_commands(window, monitor, database, wait, complaints):
    window.workspace.profile.read_only = True
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 418)
    assert not page.kill_button.isEnabled()
    assert not monitor.run_command("Thử", "alter system x", "xong", monitor.generation)
    assert "chỉ đọc" in complaints[0]
    spaces = visit(monitor, wait, "tablespaces")
    assert not spaces.add_button.isEnabled() and "chỉ đọc" in spaces.add_button.toolTip()
    assert database.monitor.commands == []


def test_kill_that_is_refused(monitor, database, wait, monkeypatch):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 418)
    monitor.privileges.discard("ALTER SYSTEM")
    asked = answers(monkeypatch, 0)
    database.monitor.command_error = DbError("ORA-01031: insufficient privileges")
    page.kill_button.click()
    wait(lambda: not monitor.running and not monitor.busy)
    assert "không có quyền ALTER SYSTEM" in asked[0][2]
    assert "ORA-01031" in monitor.banner.text() and "không có quyền làm việc đó" in monitor.banner.text()


def test_session_marked_for_kill_is_not_an_error(monitor, database, wait, monkeypatch):
    page = visit(monitor, wait, "sessions")
    choose_row(page, wait, monitor, 418)
    answers(monkeypatch, 0)
    database.monitor.command_error = DbError("ORA-00031: session marked for kill")
    page.kill_button.click()
    wait(lambda: not monitor.running)
    assert "sẽ ngắt ngay khi xong" in monitor.banner.text() and monitor.banner._tone == "success"


def test_command_is_dropped_when_the_connection_changed(monitor, database, wait, complaints):
    before = monitor.generation
    monitor._open()
    settle(monitor, wait)
    assert not monitor.run_command("Thử", "alter system x", "xong", before)
    assert "Kết nối vừa thay đổi" in complaints[0] and database.monitor.commands == []


def test_right_click_menu(monitor, wait):
    page = visit(monitor, wait, "locks")
    menu = QMenu()
    row = next(row for row in page.table.model_.rows if row["sid"] == 902)
    session_actions(monitor, menu, row)
    assert [action.text() for action in menu.actions()] == ["Xem phiên này", "Mở câu SQL trong SQL Window", "Ngắt phiên này…"]
    blocked = QMenu()
    session_actions(monitor, blocked, row | {"blocker": 418, "blocker_instance": None})
    assert "Xem phiên đang chặn nó" in [action.text() for action in blocked.actions()]
    long_running = QMenu()
    session_actions(monitor, long_running, {"sid": 1, "serial": 2, "sql_id": None})     # không rõ là phiên nào thì không cho ngắt
    assert [action.text() for action in long_running.actions()] == ["Xem phiên này"]


# --- Khóa

def test_blocking_tree(monitor, wait):
    page = visit(monitor, wait, "locks")
    root = page.tree.topLevelItem(0)
    assert page.tree.topLevelItemCount() == 1 and root.text(0) == "418,3307" and "Đang giữ khóa" in root.text(5)
    assert root.child(0).text(0) == "902,1155" and root.child(0).child(0).text(0) == "511,7741"
    assert page.summary.text().startswith("2 phiên")
    page.tree.setCurrentItem(root)
    wait(lambda: not page.details._soon.isActive() and not monitor.busy)
    assert page.kill_button.isEnabled() and page.details.row["sid"] == 418
    monitor.refresh()
    wait(lambda: not page.loading)
    assert page.details.row["sid"] == 418 and page.tree.currentItem().text(0) == "418,3307"
    page.show_button.click()
    wait(lambda: monitor.page.loaded_at and not monitor.busy)
    assert monitor.page.name == "sessions" and monitor.page.table.current()["sid"] == 418


def test_no_blocking(monitor, database, wait):
    for row in database.monitor.sessions:
        row["blocker"] = None
    page = visit(monitor, wait, "locks")
    assert "Không có phiên nào" in page.summary.text() and not page.kill_button.isEnabled()


# --- Các trang khác

def test_io_page(monitor, wait):
    page = visit(monitor, wait, "io")
    assert page.next_wait() == 3 and page.files.model_.rows[0]["reads_rate"] is None
    time.sleep(.05)
    monitor.refresh()
    wait(lambda: page.volume.points)
    assert page.files.model_.rows[0]["reads_rate"] > 0 and page.next_wait() is None


def test_undo_and_temp(monitor, wait):
    page = visit(monitor, wait, "undo_temp")
    assert page.tiles["errors"].value.text() == "2" and page.undo.proxy.rowCount() == 3
    page.undo.selectRow(0)
    wait(lambda: not page.details._soon.isActive() and not monitor.busy)
    assert page.details.row["sid"] == 418
    page.tabs.setCurrentWidget(page.temp)
    assert page.details.row is None


def test_redo_page(monitor, wait):
    page = visit(monitor, wait, "redo")
    assert page.groups.proxy.rowCount() == 6 and len(page.switches.days) == 7
    assert page.area.value.text() == "43,0%" and page.archived.value.text() == "0 nhóm"


def test_redo_without_a_recovery_area(monitor, database, wait):
    database.monitor.recovery = None
    database.monitor.settings["db_recovery_file_dest"] = None
    database.monitor.database["log_mode"] = "NOARCHIVELOG"
    page = visit(monitor, wait, "redo")
    assert page.area.value.text() == "Không dùng" and page.archived.value.text() == "Không dùng"


def test_inside_a_pluggable_database(monitor, database, wait):
    """Trong PDB, V$RESOURCE_LIMIT và V$RECOVERY_FILE_DEST trống (đã gặp trên UAT 19.33), v$database cho tên của CDB."""
    fake = database.monitor
    fake.recovery, fake._limits = None, lambda _: []
    fake.database |= {"db_name": "UATC", "here": "UAT"}
    page = visit(monitor, wait, "overview")
    monitor.refresh()
    wait(lambda: page.facts.text().startswith("PDB UAT trong UATC, PRIMARY"))
    assert page.tiles["processes"].value.text() == "39" and page.tiles["processes"].toolTip() == "Tiến trình: 39\ngiới hạn 800\ntính cho cả instance"
    assert page.tiles["area"].value.text() == "–" and page.tiles["area"].note.text() == "chỉ xem từ CDB"
    fake.settings["processes"] = "40"
    monitor.refresh()
    wait(lambda: any("Số tiến trình là 39 / 40" in finding.text for finding in page._findings))
    redo = visit(monitor, wait, "redo")
    assert redo.area.value.text() == "–" and "chỉ xem từ CDB" in redo.area.note.text() and "có bật FRA" in redo.area.toolTip()


def test_long_operations(monitor, wait):
    page = visit(monitor, wait, "long_operations")
    assert page.table.proxy.rowCount() == 2
    page.unfinished.setChecked(True)
    assert [row["opname"] for row in page.table.visible_rows()] == ["Table Scan"]


def test_parameters(monitor, wait):
    page = visit(monitor, wait, "parameters")
    page.changed.setChecked(True)
    assert [row["name"] for row in page.table.visible_rows()] == ["db_files", "processes"]


def test_alert_log(monitor, database, wait):
    page = visit(monitor, wait, "alert_log")
    page.errors_only.setChecked(True)
    assert page.table.proxy.rowCount() == 1
    page.table.selectRow(0)
    assert "ORA-01555" in page.message.toPlainText()
    page.hours.setCurrentIndex(0)
    page.hours.activated.emit(0)
    wait(lambda: not monitor.busy)
    assert "numtodsinterval" in database.log[-1]


# --- Tablespace

def spaces_page(monitor, wait, name):
    page = visit(monitor, wait, "tablespaces", name)
    wait(lambda: not page.details._soon.isActive() and not monitor.busy)
    assert page.table.current()["name"] == name
    return page


def agree(monkeypatch, fill=lambda dialog: None):
    """Người dùng điền hộp thoại rồi bấm nút chạy (nếu nút đang bật)."""
    seen = []

    def run(dialog):
        fill(dialog)
        seen.append((dialog.windowTitle(), dialog.preview.toPlainText(), dialog.problem.text()))
        return int(dialog.accept_button.isEnabled())

    monkeypatch.setattr(storage.CommandDialog, "exec", run)
    return seen


def test_add_a_datafile(monitor, database, wait, monkeypatch):
    page = spaces_page(monitor, wait, "APPS_TS_TX_DATA")
    seen = agree(monkeypatch)
    page.add_button.click()
    assert not page.add_button.isEnabled()      # đang đọc danh sách file, không bấm được lần nữa
    wait(lambda: not monitor.running and not monitor.busy and database.monitor.commands)
    assert " ".join(database.monitor.commands[0].split()) == (
        "alter tablespace APPS_TS_TX_DATA add datafile '/u01/oradata/UAT/a_txn_data05.dbf' size 1G autoextend on next 100M maxsize unlimited")
    assert seen[0][1] == database.monitor.commands[0] + ";"     # thấy câu nào thì chạy đúng câu đó
    assert "Đã thêm file" in monitor.banner.text() and page.table.current()["files"] == 5
    assert page.add_button.isEnabled()


def new_file_of(page):
    return ((page.files.current() or {}).get("file_name") or "").rpartition("/")[2]


def test_the_new_file_is_selected(monitor, wait, monkeypatch):
    page = spaces_page(monitor, wait, "APPS_TS_TX_DATA")
    agree(monkeypatch)
    page.add_button.click()
    wait(lambda: new_file_of(page) == "a_txn_data05.dbf")
    assert in_view(page.files) and page.resize_button.isEnabled()
    page.files.selectRow(0)
    monitor.refresh()       # chỉ chọn một lần, sau đó là việc của người dùng
    wait(lambda: not page.loading and not page.details._soon.isActive() and not monitor.busy)
    assert new_file_of(page) == "a_txn_data01.dbf"


def test_the_new_file_waits_for_its_own_tablespace(monitor, database, wait, monkeypatch):
    """Lệnh còn đang chạy mà người dùng đã sang xem tablespace khác."""
    import threading

    page = spaces_page(monitor, wait, "APPS_TS_TX_DATA")
    agree(monkeypatch)
    page.add_button.click()
    database.gate = threading.Event()
    wait(lambda: monitor.running)
    page.table.select(lambda row: row["name"] == "SYSTEM")
    database.gate.set()
    wait(lambda: not monitor.running and not page.loading and not page.details._soon.isActive() and not monitor.busy)
    assert page.table.current()["name"] == "SYSTEM" and page.files.model_.rows and page.files.current() is None
    page.table.select(lambda row: row["name"] == "APPS_TS_TX_DATA")
    wait(lambda: new_file_of(page) == "a_txn_data05.dbf")


def test_command_that_ends_while_the_page_is_being_read(monitor, database, wait, monkeypatch):
    """Lần đọc bắt đầu trước khi lệnh xong thì chưa có file mới, phải đọc lại."""
    page = spaces_page(monitor, wait, "APPS_TS_MEDIA")
    read, kept = page.job(), []
    monkeypatch.setattr(page, "job", lambda: read if kept else lambda connection: (kept.append(1), read(connection), time.sleep(.3))[1])
    monitor.refresh()
    assert monitor.run_command("Thử", "alter tablespace APPS_TS_MEDIA add datafile '/u01/x.dbf' size 1G", "xong", monitor.generation)
    wait(lambda: not monitor.running)
    assert page.loading and page.table.current()["files"] == 1
    wait(lambda: page.table.current()["files"] == 2)


def test_command_that_ends_on_another_page(monitor, database, wait):
    """Quay lại trang cũ phải thấy kết quả của lệnh, dù trang đó không tự tải."""
    import threading

    page = spaces_page(monitor, wait, "APPS_TS_MEDIA")
    database.gate = threading.Event()
    assert monitor.run_command("Thử", "alter tablespace APPS_TS_MEDIA add datafile '/u01/x.dbf' size 1G", "xong", monitor.generation)
    other = monitor.show_page("redo")
    wait(lambda: other.loaded_at)
    assert monitor.running
    database.gate.set()
    wait(lambda: not monitor.busy)
    assert page.table.current()["files"] == 1
    monitor.show_page("tablespaces")
    wait(lambda: page.table.current()["files"] == 2)


def test_file_sizes_stay_readable_from_one_tablespace_to_the_next(monitor, database, wait):
    """Cột vừa với file của tablespace đầu tiên, sang tablespace khác có số dài hơn thì phải rộng ra."""
    small = next(f for f in database.monitor.files if f["tablespace"] == "SYSAUX")
    small |= {"bytes": 8 * 1024**2, "used": 1024**2, "maxbytes": 0}
    large = next(f for f in database.monitor.files if f["tablespace"] == "APPS_TS_MEDIA")
    large |= {"bytes": 866 * 1024**2, "used": 430 * 1024**2, "maxbytes": 0, "file_name": "/u01/oradata/UAT/ten_file_dai_hon_nhieu_01.dbf"}
    page = spaces_page(monitor, wait, "SYSAUX")
    before = page.files.columnWidth(1)
    assert cut_cells(page) == []
    page = spaces_page(monitor, wait, "APPS_TS_MEDIA")
    assert page.files.model_.rows[0]["bytes"] == 866 * 1024**2 and cut_cells(page) == []
    assert page.files.columnWidth(1) > before
    assert page.files.sizeHintForIndex(page.files.proxy.index(0, 0)).width() <= page.files.columnWidth(0)


def test_cancelled_dialog_runs_nothing(monitor, database, wait, monkeypatch):
    page = spaces_page(monitor, wait, "APPS_TS_TX_DATA")
    monkeypatch.setattr(storage.CommandDialog, "exec", lambda dialog: 0)
    page.add_button.click()
    wait(lambda: page.add_button.isEnabled())
    assert database.monitor.commands == [] and not monitor.running


def test_add_a_tempfile(monitor, database, wait, monkeypatch):
    page = spaces_page(monitor, wait, "TEMP")
    assert page.add_button.text() == "Thêm tempfile…"
    agree(monkeypatch, lambda dialog: (dialog.size.setValue(2048), dialog.growth.grow.setChecked(False)))
    page.add_button.click()
    wait(lambda: not monitor.running and database.monitor.commands)
    assert " ".join(database.monitor.commands[0].split()) == "alter tablespace TEMP add tempfile '/u01/oradata/UAT/temp02.dbf' size 2G autoextend off"


def test_failure_to_add_a_file(monitor, database, wait, monkeypatch):
    page = spaces_page(monitor, wait, "APPS_TS_MEDIA")
    agree(monkeypatch)
    database.monitor.command_error = DbError("ORA-01119: error in creating database file '/u01/x.dbf'\nORA-27040: file create error")
    page.add_button.click()
    wait(lambda: database.monitor.commands and not monitor.running)
    assert "không tạo được file" in monitor.banner.text() and "ORA-27040" in monitor.banner.text()
    assert monitor.banner._tone == "error"


def test_bigfile_and_missing_rights_explain_the_disabled_button(monitor, database, wait):
    database.monitor.privileges = ["ALTER SYSTEM", "ALTER TABLESPACE"]
    monitor._open()
    settle(monitor, wait)
    page = spaces_page(monitor, wait, "APPS_TS_ARCHIVE")
    assert not page.add_button.isEnabled() and "bigfile" in page.add_button.toolTip()
    page.files.selectRow(0)
    assert not page.resize_button.isEnabled() and "ALTER DATABASE" in page.resize_button.toolTip()
    assert "CREATE TABLESPACE" in page.create_button.toolTip()


def test_resize_a_file(monitor, database, wait, monkeypatch):
    page = spaces_page(monitor, wait, "APPS_TS_MEDIA")
    assert not page.resize_button.isEnabled()
    page.files.selectRow(0)
    seen = agree(monkeypatch, lambda dialog: dialog.size.setValue(25 * 1024))
    page.resize_button.click()
    wait(lambda: not monitor.running and not monitor.busy)
    assert seen[0][1] == "alter database datafile '/u01/oradata/UAT/a_media01.dbf'\n  resize 25G;"
    assert page.table.current()["bytes"] == 25 * 1024**3


def test_change_growth(monitor, database, wait, monkeypatch):
    page = spaces_page(monitor, wait, "APPS_TS_MEDIA")
    page.files.selectRow(0)
    seen = agree(monkeypatch, lambda dialog: (dialog.growth.unlimited.setChecked(False), dialog.growth.limit.setValue(28 * 1024)))
    page.growth_button.click()
    wait(lambda: not monitor.running)
    assert "autoextend on next 100M maxsize 28G" in seen[0][1] and database.monitor.commands


def test_create_a_tablespace(monitor, database, wait, monkeypatch):
    page = visit(monitor, wait, "tablespaces")
    page.search.setText("apps")
    agree(monkeypatch, lambda dialog: dialog.tablespace.setText("kho_moi"))
    page.create_button.click()
    wait(lambda: database.monitor.commands and not monitor.running)
    assert " ".join(database.monitor.commands[0].split()) == (
        "create tablespace KHO_MOI datafile '/u01/oradata/UAT/kho_moi01.dbf' size 1G autoextend on next 100M maxsize unlimited")
    wait(lambda: (page.table.current() or {}).get("name") == "KHO_MOI")     # chọn sẵn tablespace vừa tạo
    assert page.search.text() == "" and in_view(page.table)


FACTS = {"settings": {"db_files": "200", "db_block_size": "8192", "db_create_file_dest": None}, "count": 13, "groups": []}
SPACE = {"name": "USERS", "contents": "PERMANENT", "block_size": 8192, "bigfile": "NO"}
FILE = {"file_name": "/u01/users01.dbf", "bytes": 10 * 1024**3, "used": 6 * 1024**3, "autoextensible": "YES", "increment_by": 1280,
        "maxbytes": 20 * 1024**3}


def test_new_file_dialog_checks_the_path(monitor):
    dialog = NewFileDialog(monitor, SPACE, ["/u01/users01.dbf"], FACTS)
    assert dialog.path.text() == "/u01/users02.dbf" and dialog.accept_button.isEnabled()
    for path, trouble in (("", "Nhập đường dẫn"), ("users03.dbf", "đường dẫn đầy đủ"), ("/u01/", "chưa có tên file"), ("/u01/users01.dbf", "đang dùng")):
        dialog.path.setText(path)
        assert trouble in dialog.problem.text() and not dialog.accept_button.isEnabled() and dialog.preview.toPlainText() == ""
    dialog.path.setText("+data")
    assert dialog.accept_button.isEnabled()
    dialog.growth.unlimited.setChecked(False)
    dialog.growth.limit.setValue(500)
    assert "Cỡ tối đa" in dialog.problem.text()


def test_new_file_dialog_with_oracle_managed_files(monitor):
    facts = {"settings": {"db_files": "200", "db_block_size": "8192", "db_create_file_dest": "+DATA"}, "count": 13,
             "groups": [{"name": "DATA", "total_mb": 1, "free_mb": 1, "usable_file_mb": 512 * 1024}]}
    dialog = NewFileDialog(monitor, SPACE, ["+DATA/uat/users.1.2"], facts)
    assert dialog.path.text() == "" and "add datafile size 1G" in dialog.preview.toPlainText()
    assert "Nhóm đĩa DATA còn 512 GB" in dialog.note.text()


def test_new_file_dialog_when_the_file_limit_is_reached(monitor):
    facts = FACTS | {"count": 200}
    assert "db_files" in NewFileDialog(monitor, SPACE, ["/u01/users01.dbf"], facts).problem.text()
    assert NewFileDialog(monitor, SPACE | {"contents": "TEMPORARY"}, ["/u01/temp01.dbf"], facts).problem.text() == ""


def test_new_file_dialog_counts_datafiles_only_for_datafiles(monitor):
    """Tempfile không nằm trong số datafile, nói con số đó ra chỉ làm rối."""
    assert "13 / 200 datafile" in NewFileDialog(monitor, SPACE, ["/u01/users01.dbf"], FACTS).note.text()
    note = NewFileDialog(monitor, SPACE | {"contents": "TEMPORARY"}, ["/u01/temp01.dbf"], FACTS).note.text()
    assert "datafile" not in note and "hãy chắc là còn đủ" in note


def test_enter_runs_the_command_whatever_the_button_order(monitor, button_order):
    new = NewFileDialog(monitor, None, ["/u01/system01.dbf"], FACTS)
    new.show()
    QTest.keyClick(new, Qt.Key.Key_Return)      # chưa có tên tablespace
    assert new.isVisible()
    new.tablespace.setText("kho")
    resize = ResizeDialog(monitor, SPACE, FILE)
    resize.size.setValue(12 * 1024)
    for dialog in (new, NewFileDialog(monitor, SPACE, ["/u01/users01.dbf"], FACTS), resize, GrowthDialog(monitor, SPACE, FILE)):
        dialog.show()
        QApplication.processEvents()
        assert squeezed(dialog) == []
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        assert dialog.result() == 1 and not dialog.isVisible(), type(dialog).__name__


def test_new_tablespace_dialog(monitor):
    dialog = NewFileDialog(monitor, None, ["/u01/system01.dbf"], FACTS)
    assert dialog.problem.text() == "Nhập tên tablespace." and dialog.problem.property("tone") == "muted"
    dialog.tablespace.setText("1abc")
    assert "bắt đầu bằng chữ" in dialog.problem.text() and dialog.problem.property("tone") == "error"
    dialog.tablespace.setText("kho")
    assert dialog.path.text() == "/u01/kho01.dbf" and "create tablespace KHO" in dialog.preview.toPlainText()
    managed = NewFileDialog(monitor, None, ["+DATA/uat/system.1.2"], FACTS)
    managed.tablespace.setText("kho")
    assert managed.path.text() == "+DATA"


def test_resize_dialog(monitor):
    dialog = ResizeDialog(monitor, SPACE, FILE)
    assert not dialog.accept_button.isEnabled()
    dialog.size.setValue(5 * 1024)
    assert "nhỏ hơn phần đang chứa" in dialog.problem.text()
    dialog.size.setValue(12 * 1024)
    assert dialog.preview.toPlainText().endswith("resize 12G;")


def test_growth_dialog(monitor):
    dialog = GrowthDialog(monitor, SPACE, FILE)
    assert dialog.growth.values() == (True, 10, 20 * 1024)
    dialog.growth.grow.setChecked(False)
    assert dialog.preview.toPlainText().endswith("autoextend off;") and not dialog.growth.step.isEnabled()
    fixed = GrowthDialog(monitor, SPACE, FILE | {"autoextensible": "NO", "maxbytes": 0, "increment_by": 0})
    assert fixed.growth.values()[0] is False
    fixed.growth.grow.setChecked(True)
    assert "autoextend on next 100M maxsize unlimited" in fixed.preview.toPlainText()


@pytest.mark.parametrize("text, value", [("500", 500), ("500M", 500), ("10 G", 10240), ("1,5g", 1536), ("2T", 2 * 1024 * 1024), ("20 GB", 20480), ("1.5 gb", 1536)])
def test_size_box_reads_units(app, text, value):
    box = SizeBox(100, 4 * 1024 * 1024)
    assert box.validate(text, 0)[0] == QValidator.State.Acceptable and box.valueFromText(text) == value


def test_size_box_limits_and_steps(app):
    box = SizeBox(100, 32767)
    assert box.validate("40G", 0)[0] == QValidator.State.Intermediate and box.validate("abc", 0)[0] == QValidator.State.Invalid
    assert box.validate("", 0)[0] == QValidator.State.Intermediate
    assert box.text() == "100 MB"
    box.setValue(2048)
    assert box.text() == "2 GB"
    box.stepBy(1)
    assert box.value() == 3072
    box.setValue(500)
    box.stepBy(1)
    assert box.value() == 600


def type_into(box, text):
    """Gõ dở vào ô dung lượng, chưa rời ô."""
    box.lineEdit().setText(text)


def test_size_that_cannot_be_used_stops_the_command(monitor):
    """Qt lặng lẽ giữ giá trị cũ khi chữ gõ vào không hợp lệ, nên lệnh có thể khác con số đang thấy."""
    dialog = ResizeDialog(monitor, SPACE, FILE)
    type_into(dialog.size, "40G")       # file 8K block tối đa gần 32 GB
    assert "Dung lượng phải từ 1 MB tới 32 GB" in dialog.problem.text() and not dialog.accept_button.isEnabled()
    type_into(dialog.size, "12G")
    assert dialog.accept_button.isEnabled() and dialog.preview.toPlainText().endswith("resize 12G;")
    new = NewFileDialog(monitor, SPACE, ["/u01/users01.dbf"], FACTS)
    type_into(new.size, "")
    assert "Dung lượng phải" in new.problem.text() and new.preview.toPlainText() == ""
    type_into(new.size, "2G")
    type_into(new.growth.step, "99999G")
    assert "Dung lượng phải" in new.problem.text()
    new.growth.grow.setChecked(False)       # không tự tăng thì ô đó không còn ý nghĩa
    assert new.accept_button.isEnabled() and "size 2G autoextend off" in " ".join(new.preview.toPlainText().split())


# --- Bảng số liệu

def make_table(rows, **options):
    table = DataTable([Column("id", "Mã"), Column("n", "Số", "integer"), Column("p", "Đầy", "percent"), Column("s", "Cỡ", "size")], ("id",), **options)
    table.show_rows(rows)
    return table


def rows_of(*items):
    return [{"id": key, "n": n, "p": p, "s": s} for key, n, p, s in items]


def test_table_sorts_numbers_and_blanks(app):
    table = make_table(rows_of(("a", 10, 5.0, 1), ("b", 9, None, 2), ("c", None, 99.0, 3)), sort=("n", True))
    assert [row["id"] for row in table.visible_rows()] == ["a", "b", "c"]
    table.sort_by("n", False)
    assert [row["id"] for row in table.visible_rows()] == ["c", "b", "a"]


def test_table_update_in_place(app):
    table = make_table(rows_of(("a", 1, 1, 1), ("b", 2, 2, 2), ("c", 3, 3, 3)))
    table.select(lambda row: row["id"] == "b")
    seen = []
    table.chosen.connect(seen.append)
    table.show_rows(rows_of(("d", 4, 4, 4), ("b", 20, 2, 2), ("c", 3, 3, 3)))
    assert table.current()["n"] == 20 and seen[-1]["n"] == 20
    assert {row["id"] for row in table.model_.rows} == {"b", "c", "d"}
    table.show_rows([])
    assert table.current() is None and seen[-1] is None


def in_view(table):
    return table.viewport().rect().contains(table.viewport().rect().center().x(), table.visualRect(table.currentIndex()).center().y())


@pytest.fixture
def long_table(app):
    """Bảng 40 dòng xếp theo số giảm dần, chỉ thấy được vài dòng."""
    made = DataTable([Column("id", "Mã"), Column("n", "Số", "integer"), Column("s", "Ghi chú")], ("id",), sort=("n", True))
    made.rows = [{"id": f"r{n:02d}", "n": 100 - n, "s": "x" * 60} for n in range(40)]
    made.show_rows(made.rows)
    made.resize(300, 200)
    made.show()
    app.processEvents()
    yield made
    discard(made)


def test_a_watched_row_is_followed_when_it_moves(long_table):
    table = long_table
    table.select(lambda row: row["id"] == "r02")
    table.horizontalScrollBar().setValue(table.horizontalScrollBar().maximum())
    across = table.horizontalScrollBar().value()
    assert across > 0 and in_view(table)
    table.show_rows([row | {"n": 0 if row["id"] == "r02" else row["n"]} for row in table.rows])      # rơi xuống cuối
    assert table.current()["id"] == "r02" and in_view(table) and table.verticalScrollBar().value() > 20
    assert table.horizontalScrollBar().value() == across


def test_the_table_stays_where_the_user_scrolled_to(long_table):
    table = long_table
    table.select(lambda row: row["id"] == "r02")
    table.verticalScrollBar().setValue(15)
    table.show_rows([row | {"n": 0 if row["id"] == "r02" else row["n"]} for row in table.rows])
    assert table.verticalScrollBar().value() == 15 and not in_view(table)


def test_a_shrinking_table_keeps_the_watched_row(long_table, app):
    table = long_table
    last = max(number for number in range(40) if table.visualRect(table.proxy.index(number, 0)).bottom() < table.viewport().height())
    table.setCurrentIndex(table.proxy.index(last, 0))
    before = table.verticalScrollBar().value()
    table.resize(300, 120)
    app.processEvents()
    assert in_view(table) and table.verticalScrollBar().value() > before


def test_columns_follow_longer_values_but_not_the_ones_set_by_hand(app):
    table = make_table(rows_of(("a", 1, 1, 1024)))
    table.resize(900, 200)
    table.show()
    app.processEvents()
    assert table._by_hand == set()
    before = [table.columnWidth(number) for number in range(4)]
    table.show_rows(rows_of(("a", 123_456_789_012, 1, 1023 * 1024**2)))
    assert table.columnWidth(1) > before[1] and cut_cells(table) == []
    wide = table.columnWidth(1)
    table.show_rows(rows_of(("a", 1, 1, 1024)))
    assert table.columnWidth(1) == wide         # số ngắn lại thì không co giật theo
    table.horizontalHeader().resizeSection(1, 60)
    table.show_rows(rows_of(("a", 123_456_789_012, 1, 1023 * 1024**2)))
    assert table.columnWidth(1) == 60


def test_paths_keep_their_file_name(app):
    path = "+DATA/UATC/0A1B2C3D4E5F60718293A4B5C6D7E8F9/DATAFILE/a_txn_data.345.1098765432"
    table = DataTable([Column("path", "File", "path"), Column("text", "Chữ")], ("path",))
    table.show_rows([{"path": path, "text": path}])
    assert table.sizeHintForIndex(table.proxy.index(0, 0)).width() <= table.columnWidth(0) and table.columnWidth(1) == 320


def test_columns_fit_the_rows_a_filter_brings_back(app):
    table = make_table(rows_of(("a", 1, 1, 1)))
    table.refilter(lambda row: row["id"] != "b")
    table.show_rows(rows_of(("a", 1, 1, 1), ("b", 123_456_789_012, 1, 1)))
    before = table.columnWidth(1)
    table.refilter(lambda row: True)
    assert table.columnWidth(1) > before


def test_cells_show_one_tidy_line(app):
    table = DataTable([Column("sql", "Câu SQL")], ("sql",))
    table.show_rows([{"sql": "\n   select a,\n\t       b\n  from t\n"}])
    assert table.proxy.index(0, 0).data() == "select a, b from t"
    assert table.current() is None and table.model_.rows[0]["sql"].startswith("\n")        # bản sao chép vẫn nguyên văn


def test_table_with_repeated_keys(app):
    table = make_table(rows_of(("a", 1, 1, 1), ("a", 2, 2, 2)))
    table.show_rows(rows_of(("a", 5, 1, 1), ("a", 6, 2, 2), ("a", 7, 2, 2)))
    assert [row["n"] for row in table.model_.rows] == [5, 6, 7]


def test_table_filter_uses_what_is_shown(app):
    table = make_table(rows_of(("kho", 1234, 5.5, 2048), ("bán", 9, 6.5, 1024**3)))
    table.filter("1.234")
    assert [row["id"] for row in table.visible_rows()] == ["kho"]
    table.filter("GB bán")
    assert [row["id"] for row in table.visible_rows()] == ["bán"]


def test_table_copy_and_export(app, tmp_path):
    import openpyxl

    table = make_table(rows_of(("a", 1, 50.0, 1536 * 1024), ("b", 2, None, None)))
    table.selectAll()
    table.copy()
    assert QApplication.clipboard().text() == "Mã\tSố\tĐầy\tCỡ (MB)\na\t1\t50.0\t1.5\nb\t2\t\t"
    table.filter("b 2")
    table.export_to(str(tmp_path / "x.csv"))
    assert (tmp_path / "x.csv").read_text("utf-8-sig").splitlines() == ["Mã,Số,Đầy,Cỡ (MB)", "b,2,,"]
    table.filter("")
    table.export_to(str(tmp_path / "x.xlsx"))
    sheet = openpyxl.load_workbook(tmp_path / "x.xlsx").active
    assert [cell.value for cell in sheet[2]] == ["a", 1, 50, 1.5]


@pytest.mark.parametrize("value, kind, wanted", [
    (None, "size", ""), (1536, "size", "1,5 KB"), (2048, "speed", "2 KB/s"), (3.14159, "decimal", "3,14"), (1234, "integer", "1.234"),
    (5.25, "ms", "5,25 ms"), (250.4, "ms", "250 ms"), (99.95, "percent", "100,0%"), (75, "seconds", "1:15"), (1234, "text", "1234"),
    (dt.datetime(2026, 12, 25, 8, 5), "date", "25/12/2026 08:05:00"), ("UNLIMITED", "integer", "UNLIMITED"),
])
def test_shown(value, kind, wanted):
    assert shown(value, kind) == wanted


def test_table_paints_without_errors(app):
    table = make_table(rows_of(("a", 1, 97.0, 1), ("b", 2, 88.0, 1), ("c", 3, 5.0, 1), ("d", 4, None, 1)), mark=lambda row: ("dot", "success", True))
    table.resize(700, 200)
    table.selectRow(0)
    table.show()
    assert not table.grab().isNull()


# --- Biểu đồ

@pytest.mark.parametrize("highest, binary, wanted", [
    (0, False, (1.0, .5)), (.02, False, (.02, .005)), (9, False, (10, 5)), (97, False, (100, 50)), (101, False, (150, 50)), (1840, False, (2000, 500)),
    (3 * 1024**2, True, (3 * 1024**2, 1024**2)), (900 * 1024, True, (1000 * 1024, 500 * 1024)),
    (0, True, (1024, 512)), (300, True, (1024, 512)),
])
def test_nice_top(highest, binary, wanted):
    assert nice_top(highest, binary) == pytest.approx(wanted)


def chart(**options):
    return TimeChart("Thử", [Series("a", "Đọc", "chart_blue"), Series("b", "Ghi", "chart_ochre")], **options)


def test_chart_breaks_the_line_where_nothing_was_measured(app):
    drawn = chart()
    for at in (0, 5, 10, 300, 305):
        drawn.add(at, {"a": 1, "b": 2})
    drawn.add(310, {"a": None, "b": 1})
    assert [len(run) for run in drawn._runs()] == [3, 2]


@pytest.mark.parametrize("stacked", [False, True])
@pytest.mark.parametrize("points", [0, 1, 2, 60])
def test_chart_paints(app, stacked, points):
    drawn = chart(stacked=stacked)
    drawn.resize(320, 170)
    for at in range(points):
        drawn.add(1_800_000_000 + 5 * at, {"a": at % 7, "b": 3})
    drawn._point_to(0 if points else None)
    drawn.show()
    assert not drawn.grab().isNull()


@pytest.mark.parametrize("binary, form", [(False, units.short), (True, lambda value: f"{units.size(value)}/s")])
def test_every_mark_on_the_axis_reads_differently(app, binary, form):
    drawn = TimeChart("Thử", [Series("a", "Đọc", "chart_blue")], form, binary=binary)
    for value in (0, 0, 1, 40, 700, 5_000, 3_000_000):
        drawn.add(len(drawn.points), {"a": value})
        names = [form(tick) for tick in drawn._axis()[1]]
        assert len(set(names)) == len(names), names


def test_waiting_text_is_not_struck_through_by_a_grid_line(app):
    drawn = chart()
    drawn.resize(320, 170)
    picture = drawn.grab().toImage()
    metrics = QFontMetrics(drawn._fonts()[0])
    top, ticks = drawn._axis()
    area = drawn._plot_area(metrics, [units.short(tick) for tick in ticks])
    y = round(area.bottom() - area.height() * ticks[1] / top)
    middle, half = round(area.center().x()), metrics.horizontalAdvance("Đang chờ số liệu…") / 2
    colors = lambda x: {picture.pixelColor(round(x), y + near).name() for near in (-1, 0, 1)}
    assert len(colors(area.left() + 6)) > 1                                              # vạch vẫn có ở ngoài chữ
    assert len(colors(middle - half - 4)) == len(colors(middle + half + 4)) == 1         # hai bên sát chữ thì trống


def test_chart_reading_lists_every_series(app):
    drawn = chart()
    drawn.add(1_800_000_000, {"a": 12.5, "b": None})
    drawn.add(1_800_000_005, {"a": 15, "b": 2})
    assert "Đọc" in drawn.reading(1) and "Ghi" in drawn.reading(1) and "Ghi" not in drawn.reading(0)
    assert drawn.as_text().splitlines()[0] == "Lúc\tĐọc\tGhi" and len(drawn.as_text().splitlines()) == 3


def test_chart_keyboard(app):
    drawn = chart()
    for at in range(3):
        drawn.add(1_800_000_000 + at, {"a": 1, "b": 1})
    drawn.resize(300, 160)
    drawn.show()
    QTest.keyClick(drawn, Qt.Key.Key_Left)
    assert drawn._hover == 2
    QTest.keyClick(drawn, Qt.Key.Key_Left)
    assert drawn._hover == 1


def test_hour_map_and_tile_paint(app):
    heat = HourMap("Thử", "lần")
    heat.show_counts([dt.date(2026, 12, 25)], {(dt.date(2026, 12, 25), 8): 4})
    tile = Tile("Thử")
    for percent in (None, 10, 90, 99):
        tile.say("1", "2", percent)
        assert not tile.grab().isNull()
    heat.resize(600, heat.height())
    assert not heat.grab().isNull()


def test_tile_shortens_its_words_to_the_room(app):
    tile = Tile("Vùng khôi phục (FRA)")
    tile.say("1", "giới hạn 1000", more="cao nhất 612")
    tile.resize(600, 80)
    tile.show()
    assert tile.note.text() == "giới hạn 1000, cao nhất 612" and tile.name.text() == "Vùng khôi phục (FRA)"
    room = tile.note.fontMetrics().horizontalAdvance("giới hạn 1000, cao nhất 6") + 24
    tile.resize(room, 80)
    assert tile.note.text() == "giới hạn 1000"          # không để lại con số bị cắt giữa chừng
    tile.resize(60, 80)
    assert tile.note.text().endswith("…") and tile.name.text().endswith("…")
    assert tile.toolTip() == "Vùng khôi phục (FRA): 1\ngiới hạn 1000\ncao nhất 612"
    tile.resize(600, 80)
    assert tile.note.text() == "giới hạn 1000, cao nhất 612"


def test_legend_wraps_instead_of_being_cut(app):
    chart = TimeChart("Thử", [Series(key, f"Mục thứ {key}", "chart_blue") for key in "abcdef"], stacked=True)
    chart.add(1_800_000_000, dict.fromkeys("abcdef", 1234.0))
    metrics = QFontMetrics(chart._fonts()[0])
    for width in range(230, 1400, 45):
        chart.resize(width, 200)
        rows = chart._legend(metrics)
        assert [item.key for row in rows for item, _ in row] == list("abcdef")
        assert all(sum(14 + metrics.horizontalAdvance(words) for _, words in row) <= width - 24 for row in rows)
        assert chart._plot_area(metrics, ["0"]).top() == 12 + 18 * (1 + len(rows)) + 6 and not chart.grab().isNull()
    assert len(rows) == 1 and rows[0][0][1] == f"Mục thứ a  {units.short(1234)}"        # rộng thì ghi cả giá trị
    chart.resize(230, 200)
    assert len(chart._legend(metrics)) > 1


@pytest.mark.parametrize("width, tiles, charts", [(1500, 6, 3), (1040, 6, 3), (900, 3, 2), (640, 3, 1)])
def test_overview_never_hides_its_right_side(window, monitor, app, wait, width, tiles, charts):
    window.dock.hide()
    page = visit(monitor, wait, "overview")
    window.setMinimumWidth(0)
    window.resize(width, 760)
    app.processEvents()
    if window.width() > width:
        pytest.skip("chữ của máy này to, cửa sổ không hẹp được tới mức đó")
    seen = page.findChild(QScrollArea).viewport()

    def hidden():
        left = lambda widget: widget.mapTo(seen, widget.rect().topLeft()).x()
        return [widget.title for widget in [*page.tiles.values(), page.waits, page.disk, page.redo]
                if left(widget) < 0 or left(widget) + widget.width() > seen.width()]

    wait(lambda: page._columns == (tiles, charts) and not hidden())
    assert len({(widget.x(), widget.y()) for widget in (page.waits, page.cpu, page.disk, page.commits, page.runs, page.redo)}) == 6


def test_no_page_pushes_the_window_wider(window, monitor, app, wait):
    window.resize(1100, 700)
    for name in NAMES:
        visit(monitor, wait, name)
        app.processEvents()
        assert window.width() == 1100, name


def test_lock_summary_uses_the_free_room(window, monitor, app, wait):
    """Đủ chỗ thì một dòng, hẹp thì xuống dòng, không bao giờ mất chữ."""
    page = visit(monitor, wait, "locks")
    line = page.summary.fontMetrics().lineSpacing()
    for width in (1100, 1700):
        window.resize(width, 700)
        app.processEvents()
        app.processEvents()
        room = page.summary.width()
        assert page.summary.heightForWidth(room) <= page.summary.height()
        assert (page.summary.heightForWidth(room) > 1.5 * line) == (page.summary.fontMetrics().horizontalAdvance(page.summary.text()) > room)
    assert page.summary.heightForWidth(room) < 1.5 * line


def test_light_and_dark(app, monitor, wait):
    from ssql.ui import theme

    try:
        for name in ("overview", "redo", "tablespaces"):
            visit(monitor, wait, name)
            theme.apply(app, "dark")
            assert not monitor.grab().isNull()
            theme.apply(app, "light")
    finally:
        theme.apply(app, "light")


# --- Database trả về ít hơn mong đợi

@pytest.fixture
def replies(database):
    """Đổi câu trả lời của mọi truy vấn giám sát."""
    def change(rows_for):
        real = database.monitor.answer

        def answer(sql, binds):
            found = real(sql, binds)
            return found and (rows_for(found[0], found[1]), found[1])

        database.monitor.answer = answer

    return change


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("empty", [True, False], ids=["không có dòng nào", "mọi cột đều NULL"])
def test_pages_with_nothing_to_show(monitor, database, wait, replies, name, empty):
    """Bản Oracle khác, thiếu quyền một phần hay instance vừa khởi động thì số liệu trống là chuyện thường."""
    def change(rows, names):
        if empty or "startup_time" in names:        # v$instance thì lúc nào cũng có đủ
            return [] if empty else rows
        return [(None,) * len(names)]

    replies(change)
    page = visit(monitor, wait, name)
    for _ in range(2):      # lần thứ hai mới có hiệu số giữa hai lần đo
        page.loaded_at = None
        monitor.refresh()
        wait(lambda: page.loaded_at and not monitor.busy)
    assert not page.loading and not monitor.grab().isNull()


def test_a_page_that_breaks_can_be_read_again(monitor, wait, monkeypatch):
    page = visit(monitor, wait, "sessions")
    caught = []
    monkeypatch.setattr("sys.excepthook", lambda *a: caught.append(a[1]))
    with monkeypatch.context() as patch:
        patch.setattr(type(page), "fill", lambda self, data: 1 / 0)
        monitor.refresh()
        wait(lambda: caught)
    assert not page.loading
    page.loaded_at = None
    monitor.refresh()
    wait(lambda: page.loaded_at and not monitor.busy)


def test_blocker_on_another_instance(monitor, database, wait):
    """RAC: phiên chặn có thể nằm ở instance khác, số phiên một mình thì chỉ nhầm người."""
    row = next(row for row in database.monitor.sessions if row["blocker"] is not None)
    row["blocker_instance"] = 2
    page = visit(monitor, wait, "sessions")
    shown_row = next(item for item in page.table.model_.rows if item["sid"] == row["sid"])
    assert shown_row["blocker"] == f"{row['blocker']} ở instance 2"


def test_process_list_by_kind(monitor, wait):
    page = visit(monitor, wait, "processes")
    counts = []
    for index in range(page.view.count()):
        page.view.setCurrentIndex(index)
        counts.append((page.view.itemData(index), len(page.table.visible_rows())))
    counts = dict(counts)
    assert counts["all"] == sum(value for key, value in counts.items() if key != "all") and min(counts.values()) > 0


def test_interval_edited_by_hand(window, monitor, wait):
    monitor._settings.setValue("monitor/sessions", "mười giây")
    page = visit(monitor, wait, "sessions")
    assert monitor._every(page) == page.every


def test_questions_without_a_session(window, monitor, wait):
    page = visit(monitor, wait, "sessions")
    window.workspace.disconnect()
    assert not monitor.ask(lambda connection: 1, lambda _: None, page)
    monitor.refresh()
    assert "Chưa kết nối" in monitor.status.text()
    monitor.open_sql(None)
    monitor.open_sql({"sid": 1, "sql_id": None})
    monitor.kill(None)
    monitor.stop()


def test_session_that_arrives_after_the_connection_changed(monitor, database, wait):
    import threading

    database.gate = threading.Event()
    logins = database.logins
    monitor._open()
    monitor._open()     # lần mở trước không còn được chờ
    wait(lambda: database.logins == logins + 2)
    database.gate.set()
    settle(monitor, wait)
    wait(lambda: database.open_connections == 3)


def test_connection_lost_during_a_command(window, monitor, database, wait, monkeypatch):
    """Lệnh DDL đang chạy trên máy chủ mà người dùng ngắt kết nối: cửa sổ không được kẹt ở trạng thái đang chạy."""
    import threading

    database.gate = threading.Event()
    logins = database.logins
    assert monitor.run_command("Thử", "alter system x", "xong", monitor.generation)
    assert monitor.running
    wait(lambda: database.logins == logins + 1)
    window.workspace.disconnect()
    assert not monitor.running
    database.gate.set()
    wait(lambda: database.open_connections == 0)
    assert database.monitor.commands == []


def test_only_one_command_at_a_time(monitor, database, wait, complaints):
    import threading

    database.gate = threading.Event()
    assert monitor.run_command("Thử", "alter system x", "xong", monitor.generation)
    assert not monitor.run_command("Thử", "alter system y", "xong", monitor.generation)
    assert "Đang chạy một lệnh khác" in complaints[0]
    database.gate.set()
    wait(lambda: not monitor.running)
    assert database.monitor.commands == ["alter system x"]


def test_command_session_that_cannot_open(monitor, database, wait):
    database.fail_connect = DbError("ORA-00020: maximum number of processes (800) exceeded")
    assert monitor.run_command("Thử", "alter system x", "xong", monitor.generation)
    wait(lambda: not monitor.running)
    assert "ORA-00020" in monitor.banner.text() and database.monitor.commands == []


def test_menu_of_the_tablespace_page(monitor, wait, monkeypatch):
    page = spaces_page(monitor, wait, "APPS_TS_MEDIA")
    seen = []
    monkeypatch.setattr(QMenu, "exec", lambda menu, *a: seen.append([(a.text(), a.isEnabled()) for a in menu.actions() if a.text()]))
    table = page.table
    table.customContextMenuRequested.emit(table.visualRect(table.currentIndex()).center())
    files = page.files
    files.selectRow(0)
    files.customContextMenuRequested.emit(files.visualRect(files.currentIndex()).center())
    assert ("Thêm datafile…", True) in seen[0] and ("Đổi cỡ file…", True) in seen[1] and ("Tự tăng cỡ…", True) in seen[1]


def test_offline_and_read_only_tablespaces(monitor, database, wait, replies):
    def close(rows, names):
        if "status" not in names or "bigfile" not in names:
            return rows
        at = names.index("status")
        return [row[:at] + ("READ ONLY" if number else "OFFLINE",) + row[at + 1 :] for number, row in enumerate(rows)]

    replies(close)
    page = visit(monitor, wait, "tablespaces")
    marks = {row["status"]: page.mark(row)[0] for row in page.table.model_.rows}
    assert marks == {"OFFLINE": "ban", "READ ONLY": "lock"}


def test_introduction_survives_missing_rights_but_not_a_lost_connection(database):
    from ssql.db.backend import ConnectSpec
    from ssql.ui.monitor.window import introduce

    connection = database.connect(ConnectSpec("apps", "x", "UAT"))
    database.monitor.answer = lambda sql, binds: (_ for _ in ()).throw(DbError("ORA-00942: table or view does not exist"))
    assert introduce(connection) == ([], [], [])
    database.monitor.answer = lambda sql, binds: (_ for _ in ()).throw(DbError("DPY-4011: x"))
    with pytest.raises(DbError):
        introduce(connection)
    connection.close()


def test_connection_replaced_while_a_command_logs_in(monitor, database, wait):
    """Phiên cho lệnh quản trị mở xong thì kết nối đã khác: đóng phiên đó, không chạy gì trên database mới."""
    import threading

    database.gate = threading.Event()
    logins = database.logins
    assert monitor.run_command("Thử", "alter system x", "xong", monitor.generation)
    wait(lambda: database.logins == logins + 1)
    monitor._open()
    wait(lambda: database.logins == logins + 2)
    database.gate.set()
    settle(monitor, wait)
    wait(lambda: database.open_connections == 3)
    assert database.monitor.commands == []


def test_choice_changed_then_page_left(monitor, wait):
    """Đổi lựa chọn lúc đang đọc rồi sang trang khác: quay lại phải thấy số liệu của lựa chọn mới."""
    page = visit(monitor, wait, "top_sql")
    monitor.refresh()
    monitor.refresh()       # đang đọc rồi thì không đọc chồng
    assert page.loading
    page.order.setCurrentIndex(2)
    page.order.activated.emit(2)
    assert page.again
    monitor.show_page("sessions")
    wait(lambda: not page.loading and not monitor.busy)
    assert page.paused
    before = page.loaded_at
    monitor.show_page("top_sql")
    wait(lambda: page.loaded_at != before and not page.loading)


def test_long_text_and_column_help_in_tooltips(monitor, wait):
    from PyQt6.QtCore import QModelIndex, Qt

    model = visit(monitor, wait, "top_sql").table.model_
    column = next(i for i, column in enumerate(model.columns) if column.key == "sql_text")
    assert model.data(model.index(0, column), Qt.ItemDataRole.ToolTipRole).startswith("select")
    assert model.data(QModelIndex()) is None
    tips = [model.headerData(i, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole) for i in range(model.columnCount())]
    assert tips == [column.tip or None for column in model.columns]


def test_headers_are_readable_before_any_data(app):
    from PyQt6.QtGui import QFont, QFontMetrics

    table = DataTable([Column("a", "Một tiêu đề cột khá dài"), Column("b", "Bê")], ("a",))
    table.resize(600, 200)
    table.show()
    bold = QFont(table.font())
    bold.setWeight(QFont.Weight.DemiBold)
    assert table.columnWidth(0) > QFontMetrics(bold).horizontalAdvance("Một tiêu đề cột khá dài")
    table.show_rows([{"a": "x" * 40, "b": None}])       # có số liệu rồi thì nới theo số liệu
    assert table.columnWidth(0) >= QFontMetrics(table.font()).horizontalAdvance("x" * 40)
    discard(table)
