import pytest

from conftest import discard
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QInputMethodEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QToolButton

from ssql.db.backend import DbError
from ssql.db.dictionary import DbObject
from ssql.ui import windows as windows_module
from ssql.ui import main as main_module
from ssql.ui.grid import ResultGrid
from ssql.ui.windows import PlanView


@pytest.fixture
def run(window, wait):
    def execute(text, cursor=None, tab=None):
        tab = tab or window.new_sql()
        tab.editor.setText(text)
        if cursor is not None:
            tab.editor.setCursorPosition(*cursor)
        tab.execute()
        wait(lambda: not tab.running)
        return tab

    return execute


def grid_of(tab) -> ResultGrid:
    return next(tab.results.widget(i) for i in range(tab.results.count()) if isinstance(tab.results.widget(i), ResultGrid))


def test_query_pages_in(run, wait):
    tab = run("select * from oe_order_headers_all")
    grid = grid_of(tab)
    assert grid.model.rowCount() == 200 and "còn nữa" in grid.status.text()
    grid.load_more()
    wait(lambda: grid.model.rowCount() == 400)
    grid.load_all()
    wait(lambda: not grid.model.rowset.has_more)
    assert grid.model.rowCount() == 1000 and not grid.more.isEnabled()


@pytest.mark.parametrize("table, rows", [("rong", 0), ("vai_dong", 3), ("vua_mot_trang", 200)])
def test_small_results(run, wait, database, table, rows):
    before = database.open_cursors
    tab = run(f"select * from {table}")
    grid = grid_of(tab)
    grid.load_all()
    wait(lambda: not grid.model.rowset.has_more)
    assert grid.model.rowCount() == rows and grid.model.columnCount() == 6
    assert "Truy vấn xong" in tab.log.toPlainText() and "DPY" not in tab.log.toPlainText()
    assert database.open_cursors == before


def test_export_waits_for_the_rows_still_on_the_way(run, wait):
    grid = grid_of(run("select * from oe_order_headers_all"))
    exported = []
    grid.load_more(5000)        # lần đọc cuối còn đang chạy thì người dùng bấm xuất
    grid.load_all(lambda: exported.append(grid.model.rowCount()))
    wait(lambda: exported)
    assert exported == [1000]


def test_error_while_reading_more_rows(run, wait, database):
    before = database.open_cursors
    tab = run("select * from hong_giua_chung")
    grid = grid_of(tab)
    grid.load_more()
    wait(lambda: "ORA-01722" in tab.log.toPlainText())
    assert grid.model.rowCount() == 200 and not grid.more.isEnabled()
    wait(lambda: database.open_cursors == before)


def test_closing_a_tab_closes_its_cursor(run, window, wait, database):
    before = database.open_cursors
    tab = run("select * from oe_order_headers_all")
    assert database.open_cursors == before + 1
    window.close_tab(window.tabs.indexOf(tab))
    wait(lambda: database.open_cursors == before)


def test_only_statement_at_cursor_runs(run, database):
    run("select 1 from a;\nselect 2 from b;\nselect 3 from c;", cursor=(1, 3))
    assert "select 2 from b" in database.log
    assert "select 1 from a" not in database.log and "select 3 from c" not in database.log


def test_selection_runs_every_statement(window, wait, database):
    tab = window.new_sql()
    tab.editor.setText("select 'é' from a;\nselect 2 from b;\nselect 3 from c;")
    tab.editor.setSelection(0, 0, 1, 16)
    tab.execute()
    wait(lambda: not tab.running)
    assert [tab.results.tabText(i) for i in range(tab.results.count())] == ["Kết quả", "Kết quả 2", "Output", "Thông báo"]
    assert "select 3 from c" not in database.log


def test_never_commits_by_itself(run, window, wait, database):
    run("update t set a = 1")
    assert window.workspace.main.pending and window.commit_action.isEnabled()
    assert "Chưa commit" in window.transaction_label.text()
    assert database.commits == 0
    window.commit_action.trigger()
    wait(lambda: not window.workspace.main.pending)
    assert database.commits == 1 and not window.commit_action.isEnabled()


def test_rollback(run, window, wait, database):
    run("delete from t")
    window.rollback_action.trigger()
    wait(lambda: database.rollbacks == 1)
    assert database.commits == 0


def test_error_is_marked_at_position(run):
    tab = run("select 'tiếng Việt',\n       a\n  from khong_co", cursor=(0, 0))
    assert "ORA-00942" in tab.log.toPlainText()
    assert tab.editor.getCursorPosition() == (2, 7)


def test_error_position_after_substitution(window, wait, monkeypatch):
    monkeypatch.setattr(windows_module.ValuesDialog, "exec", lambda self: True)
    monkeypatch.setattr(windows_module.ValuesDialog, "values", lambda self: {"X": "123456789"})
    tab = window.new_sql()
    text = "select &x, &x from khong_co"
    tab.editor.setText(text)
    tab.execute()
    wait(lambda: not tab.running)
    assert tab.editor.getCursorPosition() == (0, text.index("khong_co"))


def test_ddl_with_pending_changes_asks_first(run, window, wait, database, monkeypatch):
    tab = run("update t set a = 1")
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: -1)
    tab.editor.setText("create table x (a number)")
    tab.execute()
    assert not tab.running and not any(sql.startswith("create") for sql in database.log)


def test_stop_running_query(window, wait):
    tab = window.new_sql()
    tab.editor.setText("select * from cham")
    tab.execute()
    wait(lambda: any("cham" in sql for sql in window.workspace.backend.log))
    assert window.stop_action.isEnabled()
    window.stop_action.trigger()
    wait(lambda: not tab.running, timeout=3)
    assert "ORA-01013" in tab.log.toPlainText()


def test_read_only_profile_blocks_writes(run, window, database):
    window.workspace.profile.read_only = True
    tab = run("delete from t")
    assert "chỉ đọc" in tab.log.toPlainText() and "delete from t" not in database.log
    run("select 1 from t")
    assert "select 1 from t" in database.log


def test_dbms_output(run):
    tab = run("begin\n  dbms_output.put_line('xin chào');\nend;")
    assert tab.output.toPlainText() == "xin chào"


def test_output_before_a_failure_is_kept(run):
    tab = run("begin\n  dbms_output.put_line('buoc 1');\n  dung_giua_chung;\n  dbms_output.put_line('buoc 2');\nend;")
    assert tab.output.toPlainText() == "buoc 1"
    assert "ORA-01403" in tab.log.toPlainText() and "tab Output" in tab.log.toPlainText()
    assert tab.editor.getCursorPosition()[0] == 2
    run("begin\n  dbms_output.put_line('lan sau');\nend;", tab=tab)
    assert tab.output.toPlainText() == "lan sau"


def test_unreadable_output_is_not_a_failed_block(run, window):
    window.workspace.main.connection.output_error = DbError("PLS-00306: wrong number or types of arguments")
    tab = run("begin\n  null;\nend;")
    assert "chạy xong" in tab.log.toPlainText() and "PLS-00306" in tab.output.toPlainText()


def test_explain_does_not_touch_pending_changes(run, window, wait):
    tab = run("update t set a = 1")
    tab.editor.setText("select * from t where a = :a")
    tab.explain()
    wait(lambda: not tab.running)
    assert any(isinstance(tab.results.widget(i), PlanView) for i in range(tab.results.count()))
    assert window.workspace.main.pending


def test_compile_reports_errors_on_the_right_line(window, wait, database):
    window.edit_object(DbObject("APPS", "XX_ORDER_PKG", "PACKAGE"))
    tab = window.current
    wait(lambda: len(tab.panes) == 2)
    assert tab.editor.text().startswith("CREATE OR REPLACE PACKAGE BODY xx_order_pkg")
    tab.editor.setText(tab.editor.text().replace("RETURN NVL(l_total, 0);", "loi_o_day;"))
    tab.execute()
    wait(lambda: not tab.running)
    assert tab.errors.count() == 1 and "Dòng 10, cột 5" in tab.errors.item(0).text()
    assert tab.editor.getCursorPosition() == (9, 4)
    assert "loi_o_day" in tab.editor.text(9)
    tab.editor.setText(tab.editor.text().replace("loi_o_day;", "RETURN 0;"))
    tab.execute()
    wait(lambda: not tab.running)
    assert tab.errors.count() == 0 and "Đã biên dịch" in tab.status.text()


def test_compile_warns_when_source_changed_on_server(window, wait, database, monkeypatch):
    window.edit_object(DbObject("APPS", "XX_ORDER_PKG", "PACKAGE"))
    tab = window.current
    wait(lambda: len(tab.panes) == 2)
    key = ("APPS", "XX_ORDER_PKG", "PACKAGE BODY")
    database.sources[key] = "PACKAGE BODY xx_order_pkg AS -- của người khác\nEND;\n"
    asked = []
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: asked.append(a) or -1)
    tab.execute()
    wait(lambda: not tab.running)
    assert asked and "của người khác" in database.sources[key]
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: 0)
    tab.execute()
    wait(lambda: not tab.running and "Đã biên dịch" in tab.status.text())
    assert "của người khác" not in database.sources[key]


def test_test_window_from_procedure(window, wait):
    window.test_object(DbObject("APPS", "XX_ORDER_PKG", "PACKAGE"), "GET_TOTAL")
    wait(lambda: window.tabs.count() == 1)
    tab = window.current
    assert ":result := xx_order_pkg.get_total(p_id => :p_id);" in tab.editor.text()
    assert [(b.name, b.type) for b in tab.current_binds()] == [("RESULT", "NUMBER"), ("P_ID", "NUMBER")]
    tab.binds.item(1, 2).setText("5")
    tab.execute()
    wait(lambda: not tab.running)
    assert tab.current_binds()[0].value == "1250000"


def test_unopened_cursor_does_not_hide_other_results(window, wait):
    tab = window.new_test()
    tab.editor.setText("begin\n  khong_mo(:rc, :result);\nend;")
    tab.binds.cellWidget(0, 1).setCurrentText("CURSOR")
    tab.binds.cellWidget(1, 1).setCurrentText("NUMBER")
    tab.execute()
    wait(lambda: not tab.running)
    assert "ORA-24338" in tab.binds.item(0, 2).text() and tab.binds.item(1, 2).text() == "1250000"
    assert "Chạy xong" in tab.log.toPlainText()


def test_test_window_cursor_and_error(window, wait):
    tab = window.new_test()
    tab.editor.setText("BEGIN\n  p(:c);\nEND;")
    tab.binds.cellWidget(0, 1).setCurrentText("CURSOR")
    tab.execute()
    wait(lambda: not tab.running)
    assert isinstance(tab.results.currentWidget(), ResultGrid)
    tab.editor.setText("BEGIN\n  raise_loi;\nEND;")
    assert tab.binds.rowCount() == 0
    tab.execute()
    wait(lambda: not tab.running)
    assert tab.editor.getCursorPosition() == (1, 2)


def test_browser_tree(window, wait):
    tree = window.browser.tree
    tables = tree.topLevelItem(0)
    tables.setExpanded(True)
    wait(lambda: tables.childCount() == 2)
    table = tables.child(0)
    table.setExpanded(True)
    wait(lambda: table.child(0).childCount() == 6)
    assert table.child(0).child(0).text(0) == "HEADER_ID   NUMBER NOT NULL"
    window.browser.filter.setText("lines")
    window.browser.reload()
    wait(lambda: tree.topLevelItem(0).childCount() == 1 and tree.topLevelItem(0).child(0).text(0) == "OE_ORDER_LINES_ALL")


def test_query_from_browser(window, wait):
    window.query_object(DbObject("ONT", "OE_ORDER_HEADERS_ALL", "TABLE"))
    wait(lambda: not window.current.running)
    assert "from ont.oe_order_headers_all t" in window.current.editor.text()
    assert grid_of(window.current).model.rowCount() == 200


def popup_items(editor):
    return [editor.popup.item(i).data(Qt.ItemDataRole.UserRole) for i in range(editor.popup.count())]


def test_completion_after_alias(window, wait, app):
    editor = window.new_sql().editor
    editor.setFocus()
    editor.setText("select h. from oe_order_headers_all h")
    editor.setCursorPosition(0, 9)
    window.activateWindow()
    wait(editor.hasFocus)
    editor.completion_wanted.emit(True)
    wait(editor.popup.isVisible)
    assert popup_items(editor)[:2] == ["header_id", "order_number"]
    QTest.keyClick(editor, Qt.Key.Key_Down)
    QTest.keyClick(editor, Qt.Key.Key_Return)
    assert editor.text() == "select h.order_number from oe_order_headers_all h"


def test_completion_of_names_and_keywords(window, wait):
    editor = window.new_sql().editor
    window.activateWindow()
    editor.setFocus()
    wait(editor.hasFocus)
    QTest.keyClicks(editor, "OE_")
    wait(lambda: editor.popup.isVisible() and "OE_ORDER_LINES_ALL" in popup_items(editor))
    editor.setText("")
    QTest.keyClicks(editor, "sel")
    wait(lambda: popup_items(editor) == ["select", "self"])


def test_vietnamese_input_method(window):
    editor = window.new_sql().editor

    def send(preedit="", commit="", start=0, length=0):
        event = QInputMethodEvent(preedit, [])
        event.setCommitString(commit, start, length)
        QApplication.sendEvent(editor, event)

    send(preedit="tiế")
    send(preedit="tiếng")
    send(commit="tiếng ")
    send(commit="viet")
    send(commit="việt", start=-4, length=4)
    assert editor.text() == "tiếng việt"
    assert editor.inputMethodQuery(Qt.InputMethodQuery.ImCursorPosition) == 10
    assert editor.inputMethodQuery(Qt.InputMethodQuery.ImSurroundingText) == "tiếng việt"
    assert editor.cursor_offset() == 10


def test_grid_copy_and_record_view(run, app):
    grid = grid_of(run("select * from t"))
    grid.table.selectRow(0)
    grid.copy(header=True)
    header, row = app.clipboard().text().split("\n")
    assert header.startswith("HEADER_ID\tORDER_NUMBER") and row.startswith("100000\t2600000\t01/12/2026")
    grid.table.setCurrentIndex(grid.model.index(4, 0))
    grid.copy_in_list()
    assert app.clipboard().text() == "(100004)"
    grid.vertical.setChecked(True)
    assert grid.model.rowCount() == 6 and grid.model.columnCount() == 1
    grid._step(1)
    assert grid.model.record == 5
    grid.vertical.setChecked(False)
    assert grid.model.rowCount() == 200


def test_lost_connection_then_reconnect(run, window, wait, monkeypatch):
    monkeypatch.setattr(main_module, "choose", lambda *a, **k: 0)
    old = window.workspace.main
    tab = run("select * from ngat_mang")
    wait(lambda: window.workspace.is_connected and window.workspace.main is not old)
    assert tab.editor.text() == "select * from ngat_mang"
    run("select 1 from t", tab=tab)
    assert grid_of(tab)


def test_separate_session(window, wait, database):
    window.workspace.settings.separate_sessions = True
    tab = window.new_sql()
    wait(lambda: tab.owns_session and not tab.running)
    tab.editor.setText("update t set a = 1")
    tab.execute()
    wait(lambda: not tab.running)
    assert tab.session.pending and not window.workspace.main.pending
    assert window.commit_action.isEnabled()
    window.rollback_action.trigger()
    wait(lambda: not tab.session.pending)
    window.close_tab(window.tabs.currentIndex())


def test_drafts_survive_restart(window, app):
    window.new_sql("select 'nháp' from dual")
    window.close()
    from ssql.config import Settings
    from ssql.ui.main import MainWindow
    from ssql.ui.workspace import Workspace

    again = MainWindow(Workspace(Settings(), window.workspace.backend))
    assert again.current.editor.text() == "select 'nháp' from dual"
    again.close()
    discard(again)


def test_reopen_closed_tab(window):
    window.new_sql("select 1 from dual")
    window.close_tab(0)
    assert window.tabs.count() == 0
    window.reopen_tab()
    assert window.current.editor.text() == "select 1 from dual"


def test_leaving_commits_only_when_told_and_waits(run, window, database, monkeypatch):
    run("update t set a = 1")
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: -1)
    assert not window._leave("Thoát") and database.commits == 0
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: 1)
    assert window._leave("Thoát") and database.commits == 1


def test_lost_helper_session_reopens_quietly(run, window, wait, monkeypatch):
    monkeypatch.setattr(main_module, "choose", lambda *a, **k: pytest.fail("không được hỏi"))
    run("update t set a = 1")
    workspace = window.workspace
    old = workspace.util
    old.submit(lambda c: c.cursor().execute("select * from ngat_mang"))
    wait(lambda: workspace.util is not old)
    assert workspace.main.pending and workspace.util.alive


def test_changing_connection_drops_separate_sessions(window, wait):
    window.workspace.settings.separate_sessions = True
    tab = window.new_sql()
    wait(lambda: tab.owns_session)
    own = tab.session
    window.workspace.disconnect()
    assert not own.alive and tab.session is None


def test_plain_values_are_bound_for_queries(window, wait, monkeypatch, database):
    monkeypatch.setattr(windows_module.BindsDialog, "exec", lambda self: True)
    bound = []
    original = __import__("fake").FakeCursor.execute
    monkeypatch.setattr("fake.FakeCursor.execute", lambda self, sql, binds=None: (bound.append(binds), original(self, sql, binds))[1])
    tab = window.new_sql()
    tab.editor.setText("select * from t where a = :a")
    tab.execute()
    wait(lambda: not tab.running)
    assert {"A": None} in bound


def test_failed_commit_keeps_the_window_open(window, wait, monkeypatch, database):
    window.workspace.settings.separate_sessions = True
    tab = window.new_sql()
    wait(lambda: tab.owns_session and not tab.running)
    tab.editor.setText("update t set a = 1")
    tab.execute()
    wait(lambda: not tab.running)

    def refuse(self):
        raise RuntimeError("ORA-02091: transaction rolled back")

    monkeypatch.setattr("fake.FakeConnection.commit", refuse)
    shown = []
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: 1)
    monkeypatch.setattr(windows_module, "show_error", lambda *a: shown.append(a))
    window.close_tab(0)
    assert window.tabs.count() == 1 and shown
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: 0)
    window.close_tab(0)
    assert window.tabs.count() == 0


def test_switch_between_light_and_dark(window, run, app):
    from ssql import config
    from ssql.ui import theme

    editor = run("select 1 from t").editor

    def paper():    # đo điểm ảnh thật, ở góc dưới bên phải là chỗ không có chữ
        app.processEvents()
        return editor.grab().toImage().pixelColor(editor.width() - 40, editor.height() - 40).name()

    light = paper()
    assert theme.current().name == "light"
    window.appearance_button.click()
    assert theme.current().name == "dark" and window.workspace.settings.appearance == "dark"
    assert config.load().appearance == "dark"
    assert paper() == theme.current().surface != light
    window.appearance_button.click()
    assert theme.current().name == "light" and paper() == light


def test_vietnamese_text_uses_a_single_font(window):
    """Font thiếu chữ thì Qt mượn từng chữ của font khác, nhìn lệch và to nhỏ không đều."""
    import os

    from PyQt6.QtGui import QFont, QTextLayout
    from PyQt6.QtWidgets import QWidget

    from ssql.ui import theme

    letters = "aàảãáạăằẳẵắặâầẩẫấậeèẻẽéẹêềểễếệiìỉĩíịoòỏõóọôồổỗốộơờởỡớợuùủũúụưừửữứựyỳỷỹýỵđ"
    title_bar = QFont("Ubuntu Sans", 11, QFont.Weight.Bold)     # Qt tự vẽ thanh tiêu đề bằng font của GNOME
    fonts = [title_bar, theme.monospace(11), window.font(), *(w.font() for w in window.findChildren(QWidget))]
    for font in {font.key(): font for font in fonts}.values():
        layout = QTextLayout(letters + letters.upper(), font)
        layout.beginLayout()
        layout.createLine()
        layout.endLayout()
        used = {run.rawFont().familyName() for run in layout.glyphRuns()}
        assert len(used) == 1 and "Ubuntu" not in used.pop()
    assert "FONTCONFIG_FILE" not in os.environ      # không lan sang trình duyệt mở từ ứng dụng


def test_arrows_are_visible_when_there_are_too_many_tabs(window, app):
    window.resize(1100, 700)
    for _ in range(16):
        window.new_sql()
    app.processEvents()
    arrows = [button for button in window.tabs.tabBar().findChildren(QToolButton) if button.isVisible() and button.arrowType() != Qt.ArrowType.NoArrow]
    assert len(arrows) == 2
    for arrow in arrows:        # mũi tên không vẽ được thì cả nút chỉ có một màu
        picture = arrow.grab().toImage()
        assert len({picture.pixel(x, y) for x in range(picture.width()) for y in range(picture.height())}) > 3
