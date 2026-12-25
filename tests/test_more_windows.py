"""Những nhánh ít gặp của các cửa sổ: lỗi biên dịch trong SQL Window, cửa sổ Test, khóa hệ thống hỏng, mở lại."""

import os
import threading

import pytest

from conftest import discard
from fake import FakeCursor
from PyQt6.QtWidgets import QFileDialog
from ssql import config, system
from ssql.config import Profile, Settings
from ssql.db.backend import DbError
from ssql.db.dictionary import DbObject
from ssql.ui import login as login_module
from ssql.ui import main as main_module
from ssql.ui.login import LoginDialog
from ssql.ui.workspace import Workspace, make_spec


@pytest.fixture
def run(window, wait):
    def execute(tab, text=None, all=False):
        if text is not None:
            tab.editor.setText(text)
        if all:
            tab.editor.selectAll()
        tab.execute()
        wait(lambda: not tab.running)
        return tab

    return execute


# --- SQL Window

def test_compile_errors_in_a_sql_window(window, run):
    """CREATE PROCEDURE chạy từ SQL Window: Oracle báo dòng tính từ chữ PROCEDURE, phải đổi về dòng trên màn hình."""
    text = "select 1 from t;\n\ncreate or replace\nprocedure p is\nbegin\n  loi_o_day;\nend;\n/\nselect 2 from t;"
    tab = run(window.new_sql(), text, all=True)
    log = tab.log.toPlainText()
    assert "Biên dịch có 1 lỗi:" in log and "dòng 6, cột 3: PLS-00201" in log
    assert tab.editor.getCursorPosition() == (5, 2) and "PLS-00201" in tab.editor.note(5)
    assert tab.results.currentWidget() is tab.log and log.count("Truy vấn xong") == 2


def test_compile_error_after_substitution(window, run, monkeypatch):
    from ssql.ui.windows import ValuesDialog

    monkeypatch.setattr(ValuesDialog, "exec", lambda dialog: [f.setText("ten_dai_hon_nhieu") for f in dialog._fields.values()] and 1)
    tab = run(window.new_sql(), "create or replace procedure &p is begin loi_o_day; end;\n/")
    assert "dòng 1, cột 41" in tab.log.toPlainText()     # cột trong ô soạn thảo, không phải trong câu đã thay
    assert tab.editor.getCursorPosition() == (0, 40)


@pytest.mark.parametrize("text, position, found, everything", [
    ("\n\nbegin\n  sai;\nend;\n/", "line 2, column 3", (3, 2), False),
    ("select 1 from t; begin sai; end;", "line 1, column 7", (0, 23), True),
    ("prompt a\n  execute   sai(1);", "line 1, column 7", (1, 12), True),
    ("begin sai(&x); end;", "line 1, column 7", (0, 6), False),
    ("begin p(&x); sai; end;", "line 1, column 22", (0, 13), False),
])
def test_block_errors_point_at_the_right_word(window, run, monkeypatch, text, position, found, everything):
    from ssql.ui.windows import ValuesDialog

    def refuse(self, sql, binds=None, real=FakeCursor.execute):
        if "sai" in sql:
            raise DbError(f"ORA-06550: {position}:\nPLS-00201: identifier 'SAI' must be declared")
        real(self, sql, binds)

    monkeypatch.setattr(FakeCursor, "execute", refuse)
    monkeypatch.setattr(ValuesDialog, "exec", lambda dialog: [f.setText("1234567890") for f in dialog._fields.values()] and 1)
    tab = run(window.new_sql(), text, all=everything)
    assert tab.editor.getCursorPosition() == found


def test_block_error_in_the_test_window(window, run, monkeypatch):
    def refuse(self, sql, binds=None, real=FakeCursor.execute):
        if "sai" in sql:
            raise DbError("ORA-06550: line 1, column 7:\nPLS-00201: identifier 'SAI' must be declared")
        real(self, sql, binds)

    monkeypatch.setattr(FakeCursor, "execute", refuse)
    tab = run(window.new_test(), "-- thử\n  begin sai; end;")
    assert tab.editor.getCursorPosition() == (1, 8)


def test_stop_reaches_a_grid_that_is_loading(window, run, wait, monkeypatch):
    from ssql.ui import grid as grid_module

    monkeypatch.setattr(grid_module, "_FETCH_ALL_CHUNK", 50)
    tab = run(window.new_sql(), "select * from t")
    grid = tab.results.widget(0)
    assert not window.stop_action.isEnabled()
    grid.load_all()
    assert window.stop_action.isEnabled()       # không phải đang chạy câu lệnh nhưng vẫn có cái để dừng
    window.stop_action.trigger()
    wait(lambda: not grid._fetching)
    assert len(grid.model.rowset.rows) == 250 and not window.stop_action.isEnabled()


def test_actions_without_a_window(window, wait):
    """Chưa mở cửa sổ nào thì các mục menu không làm gì."""
    assert window.current is None
    for action in (window.run_action, window.stop_action, window.save_action, window.plan_action, window.commit_action):
        action.setEnabled(True)
        action.trigger()
    window.close_tab(0)
    window.reopen_tab()
    window.finish_transaction(True)
    wait(lambda: not window.workspace.main.busy)
    window.workspace.disconnect()
    window.finish_transaction(True)


def test_commit_overtaken_by_a_disconnect_is_not_silent(window, wait, monkeypatch):
    """Commit còn xếp hàng mà kết nối bị ngắt thì phải nói là chưa commit."""
    shown, hold = [], threading.Event()
    monkeypatch.setattr(main_module, "show_error", lambda *a: shown.append((a[1], str(a[2]))))
    window.workspace.main.submit(lambda connection: hold.wait(5))
    window.finish_transaction(True)
    window.workspace.disconnect()
    hold.set()
    wait(lambda: shown)
    assert shown == [("Không commit được", "Phiên đã đóng")]


def test_failed_commit_is_shown(window, run, wait, database, monkeypatch):
    shown = []
    monkeypatch.setattr(main_module, "show_error", lambda *a: shown.append((a[1], str(a[2]))))
    run(window.new_sql(), "update t set a = 1")

    def refuse(connection):
        raise DbError("ORA-02091: transaction rolled back")

    monkeypatch.setattr("fake.FakeConnection.commit", refuse)
    window.commit_action.trigger()
    wait(lambda: shown)
    assert shown == [("Không commit được", "ORA-02091: transaction rolled back")]


# --- Program Window

def test_single_program_saves_without_a_slash(window, tmp_path, database, wait):
    database.sources["APPS", "P1", "PROCEDURE"] = "PROCEDURE p1 IS\nBEGIN\n  NULL;\nEND;\n"
    window.edit_object(DbObject("APPS", "P1", "PROCEDURE"))
    tab = window.current
    wait(lambda: tab.panes)
    assert tab._write(str(tmp_path / "p1.prc"))
    assert (tmp_path / "p1.prc").read_text("utf-8") == "CREATE OR REPLACE PROCEDURE p1 IS\nBEGIN\n  NULL;\nEND;\n"


def test_connection_lost_while_compiling(window, wait):
    """Phiên biên dịch tự mở lại, bấm lần nữa là chạy được."""
    tab = window.new_program(("PROCEDURE",))
    tab.editor.setText("create or replace procedure ngat_mang is begin null; end;")
    tab.execute()
    wait(lambda: not tab.running)
    assert "DPY-4011" in tab.status.text() and tab.editor.isModified()
    wait(lambda: window.workspace.util and window.workspace.util.alive and not window.workspace.util.busy)
    tab.editor.setText("create or replace procedure p is begin null; end;")
    tab.execute()
    wait(lambda: not tab.running)
    assert "Đã biên dịch procedure P" in tab.status.text()


# --- Cửa sổ Test

def test_test_window_runs_only_one_block(window, run):
    tab = window.new_test()
    for text in ("select 1 from t", "begin null; end;\n/\nbegin null; end;", ""):
        tab.editor.setText(text)
        tab.execute()
        assert "đúng một khối" in tab.log.toPlainText() and not tab.running
        tab.log.clear()


def test_test_window_results(window, run, database):
    tab = run(window.new_test(), "begin :c := p(:n); dbms_output.put_line('xin chào'); end;")
    row = {tab.binds.item(i, 0).text().upper(): i for i in range(tab.binds.rowCount())}
    assert set(row) == {"C", "N"} and "xin chào" in tab.output.toPlainText() and tab.results.currentWidget() is tab.output
    tab.binds.cellWidget(row["C"], 1).setCurrentText("CURSOR")
    tab.binds.cellWidget(row["N"], 1).setCurrentText("NUMBER")
    tab.binds.item(row["N"], 2).setText("mười")
    run(tab)
    assert "N: “mười” không phải là số" in tab.log.toPlainText()
    tab.binds.item(row["N"], 2).setText("10")
    run(tab)
    assert tab.results.count() == 3 and tab.results.tabText(2) == "c"
    before = database.open_cursors
    run(tab)        # chạy lại thì con trỏ của lần trước được đóng
    assert tab.results.count() == 3 and database.open_cursors <= before


# --- Đăng nhập

@pytest.fixture
def broken_keyring(monkeypatch):
    def refuse(*a):
        raise RuntimeError("khóa hệ thống đang khóa")

    for name in ("get", "set", "delete"):
        monkeypatch.setattr(config.PasswordStore, name, staticmethod(refuse))


def test_broken_keyring_does_not_stop_anything(app, database, broken_keyring, wait, monkeypatch):
    settings = Settings(profiles=[Profile(name="A", user="apps", host="h", target="UAT", save_password=True)])
    dialog = LoginDialog(Workspace(settings, database))
    dialog.show()
    assert "Không đọc được khóa hệ thống" in dialog.banner.text() and dialog.password.text() == ""
    dialog.password.setText("x")
    dialog._save()
    assert "không lưu được mật khẩu" in dialog.banner.text()
    from ssql.ui import dialogs

    monkeypatch.setattr(dialogs, "choose", lambda *a, **k: 0)
    dialog.password.setText("x")
    dialog.connect_button.click()
    wait(lambda: dialog.workspace.is_connected)
    dialog.workspace.disconnect()
    discard(dialog)
    dialog = LoginDialog(Workspace(settings, database))
    dialog._remove()
    assert not settings.profiles
    discard(dialog)


def test_choosing_files_in_the_login_dialog(app, database, tmp_path, monkeypatch):
    dialog = LoginDialog(Workspace(Settings(), database))
    path = tmp_path / "tnsnames.ora"
    path.write_text("UAT=(DESCRIPTION=(ADDRESS=(HOST=h)(PORT=1521))(CONNECT_DATA=(SID=UAT)))", "utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: ("", ""))
    dialog._pick_tns()
    assert dialog.alias.count() == 0
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    dialog._pick_tns()
    dialog.by_tns.setChecked(True)
    assert dialog.alias.currentText() == "UAT" and dialog.tns_address.text() == "h:1521/UAT" and config.load().tns_file == str(path)
    path.unlink()
    dialog._load_tns()
    assert "Không đọc được file" in dialog.tns_note.text()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: "")
    dialog._pick_client()
    assert dialog.banner.isHidden()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    dialog._pick_client()
    assert dialog.banner.text() and dialog.workspace.settings.instant_client == ""
    monkeypatch.setattr(login_module, "check_instant_client", lambda folder: "")
    monkeypatch.setattr(config, "try_save", lambda settings: "đĩa đầy")
    for pick in (dialog._pick_client, lambda: monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(tmp_path / "b"), "")) or dialog._pick_tns()):
        pick()
        assert "đĩa đầy" in dialog.banner.text()
    discard(dialog)


def test_user_is_required():
    with pytest.raises(ValueError, match="Chưa nhập user"):
        make_spec(Profile(host="h", target="UAT"), "x", "")
    with pytest.raises(ValueError, match="Chưa nhập SID"):
        make_spec(Profile(user="a", host="h", use_sid=True), "x", "")


# --- Mở lại ứng dụng, mở file, bản nháp

def test_what_happens_after_the_login_dialog(window, monkeypatch):
    done = []
    monkeypatch.setattr(window, "restart", lambda: done.append("mở lại"))
    monkeypatch.setattr(LoginDialog, "exec", lambda dialog: LoginDialog.RESTART)
    window.login()
    assert done == ["mở lại"] and window.tabs.count() == 0
    monkeypatch.setattr(LoginDialog, "exec", lambda dialog: 1)
    window.login()
    assert window.tabs.count() == 1     # nối xong mà chưa có cửa sổ nào thì mở sẵn một SQL Window
    window.login()
    assert window.tabs.count() == 1


def test_restart_keeps_unsaved_work(window, monkeypatch):
    started = []
    monkeypatch.setenv("SSQL_RESTARTED", "1")
    monkeypatch.setattr(system, "restart", lambda *arguments: started.append((arguments, os.environ.get("SSQL_RESTARTED"))))
    window.new_sql("select 'chưa lưu' from dual")
    window.restart()
    assert started == [((), None)]
    assert "chưa lưu" in (config.data_dir() / "nhap-1.json").read_text("utf-8")


def test_open_several_files(window, tmp_path, monkeypatch):
    for name in ("a.sql", "b.pkb"):
        (tmp_path / name).write_text("begin null; end;", "utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a: ([str(tmp_path / "a.sql"), str(tmp_path / "b.pkb")], ""))
    window.open_file()
    assert [type(w).__name__ for w in window.windows()] == ["SqlWindow", "ProgramWindow"]


def test_drafts_folder_that_cannot_be_used(app, database, monkeypatch):
    from ssql.ui.main import MainWindow

    config.data_dir().parent.mkdir(parents=True, exist_ok=True)
    config.data_dir().write_text("là file, không phải thư mục", "utf-8")
    main = MainWindow(Workspace(Settings(), database))
    assert "Không mở được bản nháp" in main.statusBar().currentMessage()
    main._draft_timer.stop()
    main._drafts.close()
    discard(main)


# --- Phiên: những lúc driver cũng lỗi theo

def test_errors_while_stopping_or_closing_are_ignored(window, run, wait, database, monkeypatch):
    calls = []

    def broken(self, *a):
        calls.append(True)
        raise DbError("DPY-1001: not connected to database")

    monkeypatch.setattr("fake.FakeConnection.cancel", broken)
    tab = window.new_sql("select /* cho_150 */ 1 from t")
    tab.execute()
    tab.stop()
    wait(lambda: not tab.running and calls)
    assert "Truy vấn xong" in tab.log.toPlainText()
    monkeypatch.setattr("fake.FakeConnection.in_transaction", broken)
    run(tab, "select 1 from t")
    assert "Truy vấn xong" in tab.log.toPlainText() and not window.workspace.main.pending
    monkeypatch.setattr("fake.FakeConnection.close", broken)
    count = len(calls)
    window.workspace.disconnect()
    wait(lambda: len(calls) >= count + 2)
    monkeypatch.undo()


# --- Gợi ý

def test_suggestions_for_a_sequence_and_a_schema(window, wait, monkeypatch, database):
    from ssql.db import dictionary

    monkeypatch.setattr(dictionary, "resolve", lambda c, owner, name: DbObject(owner, name, "SEQUENCE") if name == "SO_SEQ" else None)

    def offered(text):
        editor = window.new_sql(text).editor
        editor.setCursorPosition(0, len(text))
        for _ in range(4):
            editor.completion_wanted.emit(True)
            wait(lambda: not window.workspace.util.busy)
        return [editor.popup.item(i).text() for i in range(editor.popup.count())] if editor.popup.isVisible() else []

    assert offered("select so_seq.") and offered("select so_seq.")[0].lower().startswith("nextval")
    assert any("oe_order" in name.lower() for name in offered("select * from apps.oe_"))


def test_columns_are_offered_without_a_prefix_name(window, wait):
    editor = window.new_sql("select ord from oe_order_headers_all h").editor
    editor.setCursorPosition(0, 10)
    for _ in range(3):
        editor.completion_wanted.emit(True)
        wait(lambda: not window.workspace.util.busy)
    names = [editor.popup.item(i).text().lower() for i in range(editor.popup.count())]
    assert any("order" in name for name in names)


def test_cancelled_login_leaves_a_late_connection_closed_at_exit(app, database, wait):
    """Đang chờ máy chủ mà đóng cả ứng dụng: kết nối về sau vẫn được đóng."""
    workspace = Workspace(Settings(), database)
    dialog = LoginDialog(workspace)
    for field, text in ((dialog.user, "apps"), (dialog.password, "x"), (dialog.host, "h"), (dialog.target, "UAT")):
        field.setText(text)
    database.gate = threading.Event()
    dialog.connect_button.click()
    discard(dialog)
    database.gate.set()
    wait(lambda: database.logins == 2 and database.open_connections == 0)


def test_closing_a_test_window_closes_its_cursors(window, run, database, wait, monkeypatch):
    from ssql.ui import windows as windows_module

    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: 1)        # "Bỏ thay đổi"
    window.workspace.settings.page_size = 1     # còn dòng chưa đọc thì con trỏ còn mở
    tab = run(window.new_test(), "begin :c := p; end;")
    before = database.open_cursors
    tab.binds.cellWidget(0, 1).setCurrentText("CURSOR")
    run(tab)
    assert database.open_cursors == before + 1
    window.close_tab(window.tabs.indexOf(tab))
    wait(lambda: database.open_cursors == before)
    window.close_tab(0)
    window.execute()        # không còn cửa sổ nào thì phím F8 không làm gì
