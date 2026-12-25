"""SQL Window và Program Window: các tình huống dễ làm hỏng dữ liệu hoặc mất việc của người dùng."""

import os
import threading
from pathlib import Path

import pytest

from conftest import discard
from ssql.config import Profile
from ssql.db.backend import DbError
from ssql.db.dictionary import DbObject
from ssql.ui import main as main_module
from ssql.ui import windows as windows_module
from ssql.ui.grid import ResultGrid
from ssql.ui.windows import ProgramWindow, SqlWindow, read_text

PACKAGE = DbObject("APPS", "XX_ORDER_PKG", "PACKAGE")
BROKEN = "\ufffd"
BODY_KEY = ("APPS", "XX_ORDER_PKG", "PACKAGE BODY")
SPEC_KEY = ("APPS", "XX_ORDER_PKG", "PACKAGE")


@pytest.fixture
def answers(monkeypatch):
    """Trả lời mọi câu hỏi theo danh sách cho sẵn; ghi lại đã hỏi gì."""
    class Answers(list):
        asked: list = []

    given = Answers()
    given.asked = []

    def choose(parent, title, text, choices, detail="", careful=False):
        given.asked.append((title, text, choices, careful))
        if not given:
            pytest.fail(f"Không ngờ bị hỏi: {title}: {text}")
        return given.pop(0)

    monkeypatch.setattr(windows_module, "choose", choose)
    monkeypatch.setattr(main_module, "choose", choose)
    return given


@pytest.fixture
def run(window, wait):
    def execute(text, tab=None, finish=True, all=False):
        tab = tab or window.new_sql()
        tab.editor.setText(text)
        if all:
            tab.editor.selectAll()
        tab.execute()
        if finish:
            wait(lambda: not tab.running)
        return tab

    return execute


@pytest.fixture
def move_to(window, wait):
    """Đổi sang database khác."""
    def go(target="PROD", **more):
        window.workspace.connect(Profile(name=target, user="apps", host="h", target=target, **more), "x", lambda: None,
                                 lambda error: pytest.fail(str(error)))
        wait(lambda: window.workspace.is_connected and target in window.workspace.main.connection.place)
        wait(lambda: not window.workspace.util.busy)

    return go


def titles(tab):
    return [tab.results.tabText(index) for index in range(tab.results.count())]


# --- Giao dịch

def test_ddl_does_not_commit_a_change_that_is_still_running(window, run, wait, database, answers):
    """Tab kia đang chạy UPDATE thì lúc bấm F8 chưa ai biết sắp có thay đổi chưa commit."""
    first = run("update /* cho_200 */ t set a = 1", finish=False)
    second = run("create table x (a number)", finish=False)
    wait(lambda: not first.running and not second.running)
    assert "Chưa chạy" in second.log.toPlainText() and window.workspace.main.pending
    assert not any(sql.startswith("create") for sql in database.log)
    window.finish_transaction(False)
    wait(lambda: not window.workspace.main.pending)
    run("create table x (a number)", tab=second)
    assert "create table x (a number)" in database.log


def test_script_may_mix_its_own_changes_and_ddl(run, database, answers):
    tab = run("insert into t values (1);\ncreate table x (a number);\ndelete from t;", all=True)
    assert "Chưa chạy" not in tab.log.toPlainText() and "create table x (a number)" in database.log


def test_user_who_agreed_is_not_stopped(run, database, answers):
    tab = run("update t set a = 1")
    answers.append(0)
    run("create table x (a number)", tab=tab)
    assert "create table x (a number)" in database.log and answers.asked[0][0] == "DDL sẽ tự commit"


def test_explain_waits_behind_a_running_change(window, run, wait, database, answers):
    first = run("update /* cho_200 */ t set a = 1", finish=False)
    second = window.new_sql("select * from t")
    second.explain()
    wait(lambda: not first.running and not second.running)
    assert window.workspace.main.pending and database.rollbacks == 0


def test_commit_from_any_window(window, run, wait, database, answers):
    """Thay đổi nằm ở phiên chung, nên mở Program hay Giám sát vẫn phải thấy và commit được."""
    run("update t set a = 1")
    for other in (window.new_program(("PROCEDURE",)), window.open_monitor(), window.new_test()):
        window.tabs.setCurrentWidget(other)
        assert window._transaction_shown.isVisible() and window.commit_action.isEnabled()
    window.tabs.setCurrentWidget(window.windows()[1])
    window.commit_action.trigger()
    wait(lambda: not window.workspace.main.pending)
    assert database.commits == 1 and not window._transaction_shown.isVisible()


@pytest.mark.parametrize("sql, allowed", [
    ("select * from t", True), ("select * from t for update", False), ("select * from t where a = 'for update'", True),
    ("with a as (select 1 from t) select * from a for update of x nowait", False), ("alter session set nls_language = 'AMERICAN'", True),
    ("commit", True), ("delete from t", False), ("begin null; end;", False), ("create table x (a number)", False),
    ("grant select on t to b", False), ("lock table t in exclusive mode", False), ("set role none", False), ("merge into t using d on (1=1) when matched then update set a = 1", False),
])
def test_read_only_connection(window, run, database, sql, allowed):
    window.workspace.profile.read_only = True
    tab = run(sql)
    assert (sql in database.log) == allowed and ("chỉ đọc" in tab.log.toPlainText()) != allowed


def test_read_only_stops_test_window_and_compiling(window, wait, database, answers):
    window.workspace.profile.read_only = True
    test = window.new_test()
    test.execute()
    assert "chỉ đọc" in test.log.toPlainText() and not test.running
    program = window.new_program(("PROCEDURE",))
    program.execute()
    assert "chỉ đọc" in program.status.text() and not any(sql.lower().startswith("create") for sql in database.log)


# --- Kết quả

def test_result_tabs_keep_counting_after_the_limit(run):
    tab = run("select 1 from t;\n" * 12, all=True)
    assert titles(tab) == [f"Kết quả {number}" for number in range(3, 13)] + ["Output", "Thông báo"]
    run("select 1 from t", tab=tab)
    assert titles(tab) == ["Kết quả", "Output", "Thông báo"]


def test_dropped_results_close_their_cursors(run, wait, database):
    before = database.open_cursors
    run("select 1 from t;\n" * 12, all=True)
    wait(lambda: database.open_cursors == before + 10)


def test_thousands_of_sqlplus_lines(run):
    tab = run("prompt x\n" * 3000 + "select 1 from t;", all=True)
    assert "Truy vấn xong" in tab.log.toPlainText()


def test_ebs_script_header(run, database, monkeypatch):
    monkeypatch.setattr(windows_module.ValuesDialog, "exec", lambda self: pytest.fail("không được hỏi biến của dòng bị bỏ qua"))
    tab = run("SET VERIFY OFF\nWHENEVER SQLERROR EXIT FAILURE ROLLBACK;\nCONNECT &1/&2\nselect 1 from t;\nEXIT;", all=True)
    assert "Bỏ qua lệnh SQL*Plus: CONNECT &1/&2" in tab.log.toPlainText() and "select 1 from t" in database.log


def test_script_stops_at_the_first_error(run, database):
    tab = run("select 1 from t;\nselect * from khong_co;\nselect 2 from t;\nselect 3 from t;", all=True)
    assert "còn 2 câu chưa chạy" in tab.log.toPlainText() and "select 2 from t" not in database.log
    assert "Không có bảng" in tab.log.toPlainText()     # nguyên văn lỗi, kèm gợi ý


def test_nothing_to_run(run, window):
    tab = run("-- chỉ có chú thích")
    assert "Không có câu lệnh nào" in tab.log.toPlainText() and not tab.running


def test_same_values_are_offered_again(window, run, database, monkeypatch):
    seen = []
    monkeypatch.setattr(windows_module.ValuesDialog, "exec", lambda self: seen.append(self.values()) or [f.setText("5") for f in self._fields.values()] or 1)
    tab = run("select * from t where a = &x")
    run("select * from t where a = &x", tab=tab)
    assert seen == [{"X": ""}, {"X": "5"}] and "select * from t where a = 5" in database.log


def test_cancelled_dialogs_run_nothing(window, run, database, monkeypatch):
    monkeypatch.setattr(windows_module.ValuesDialog, "exec", lambda self: 0)
    monkeypatch.setattr(windows_module.BindsDialog, "exec", lambda self: 0)
    before = len(database.log)
    tab = run("select &x from t")
    run("select :x from t", tab=tab)
    tab.editor.setText("select &x from t")
    tab.explain()
    assert not tab.running and len(database.log) == before


def test_plan_tab_is_replaced(window, run, wait):
    tab = run("select 1 from t")
    for _ in range(2):
        tab.explain()
        wait(lambda: not tab.running)
    assert titles(tab).count("Explain Plan") == 1
    tab.editor.setText("begin null; end;")
    tab.explain()
    assert "chỉ dùng cho SELECT" in tab.log.toPlainText()
    tab.editor.setText("select * from khong_co")
    tab.explain()
    wait(lambda: not tab.running)
    assert "ORA-00942" in tab.log.toPlainText()


def test_not_connected(window, wait, monkeypatch):
    shown = []
    monkeypatch.setattr(windows_module, "show_error", lambda *a: shown.append(a[1]))
    window.workspace.disconnect()
    for tab in (window.new_sql("select 1 from t"), window.new_test(), window.new_program(("PACKAGE",))):
        tab.execute()
        assert not tab.running
    window.new_sql("select 1 from t").explain()
    assert shown == ["Chưa kết nối"] * 4
    assert not window.run_action.isEnabled() and not window.plan_action.isEnabled()


# --- Phiên riêng

def test_own_session_follows_the_connection(window, wait, database, move_to):
    """Phiên riêng còn đang mở mà đổi kết nối: tab phải nhận phiên của database mới."""
    window.workspace.settings.separate_sessions = True
    hold = database.gate = threading.Event()
    tab = window.new_sql()
    wait(lambda: database.logins == 3)
    database.gate = None
    move_to("PROD")
    wait(lambda: tab.owns_session)
    hold.set()
    wait(lambda: not tab.running and database.open_connections == 3)
    assert "PROD" in tab.session.connection.place


def test_disconnecting_while_a_session_opens(window, wait, database):
    window.workspace.settings.separate_sessions = True
    database.gate = threading.Event()
    tab = window.new_sql()
    wait(lambda: database.logins == 3)
    window.workspace.disconnect()
    database.gate.set()
    wait(lambda: not tab.running and database.open_connections == 0)
    assert not tab.owns_session and tab.log.toPlainText() == ""


def test_query_from_the_browser_runs_in_its_own_session(window, wait, database):
    window.workspace.settings.separate_sessions = True
    window.query_object(DbObject("ONT", "OE_ORDER_HEADERS_ALL", "TABLE"))
    tab = window.current
    wait(lambda: any(isinstance(tab.results.widget(i), ResultGrid) for i in range(tab.results.count())))
    assert tab.owns_session


def test_shared_session_when_the_limit_is_reached(window, wait, database):
    window.workspace.settings.separate_sessions = True
    database.fail_connect = DbError("ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit")
    window.query_object(DbObject("ONT", "OE_ORDER_HEADERS_ALL", "TABLE"))
    tab = window.current
    wait(lambda: "Truy vấn xong" in tab.log.toPlainText())
    assert "dùng phiên chung" in tab.log.toPlainText() and tab.session is window.workspace.main


# --- Program Window

@pytest.fixture
def program(window, wait):
    window.edit_object(PACKAGE)
    tab = window.current
    wait(lambda: len(tab.panes) == 2)
    return tab


def test_loading_window_has_nothing_to_run_or_save(window, wait, tmp_path):
    window.workspace.util.submit(lambda connection: __import__("time").sleep(0.2))
    window.edit_object(PACKAGE)
    tab = window.current
    assert not tab.panes and not window.run_action.isEnabled() and not window.save_action.isEnabled()
    tab.execute()
    for action in window.menu.actions()[1].menu().actions():
        action.trigger()
    assert not tab.running
    wait(lambda: len(tab.panes) == 2 and window.run_action.isEnabled() and window.save_action.isEnabled())


def test_code_of_another_database_is_not_compiled_silently(window, wait, program, move_to, database, answers):
    program.editor.setText(program.editor.text().replace("RETURN NVL(l_total, 0);", "RETURN 1;"))
    move_to("PROD")
    assert "(EBS UAT)" in window.tabs.tabText(window.tabs.indexOf(program))
    before = dict(database.sources)
    answers.append(-1)
    program.execute()
    assert not program.running and database.sources == before
    title, text, choices, careful = answers.asked[0]
    assert "EBS UAT" in text and "PROD" in text and choices == ["Biên dịch vào PROD"] and careful
    answers.append(0)
    program.execute()
    wait(lambda: not program.running)
    assert "RETURN 1;" in database.sources[BODY_KEY]
    assert "(EBS UAT)" not in window.tabs.tabText(window.tabs.indexOf(program))
    program.execute()       # đã đồng ý rồi thì không hỏi lại
    wait(lambda: not program.running and "Đã biên dịch" in program.status.text())


@pytest.fixture
def broken_program(window, wait, database):
    """Package có chú thích gõ bằng bảng mã cũ: driver đọc các byte đó thành �."""
    database.sources[BODY_KEY] = database.sources[BODY_KEY].replace("l_total NUMBER;", f"l_total NUMBER;  -- T{BROKEN}ng ti{BROKEN}n")
    window.edit_object(PACKAGE)
    wait(lambda: len(window.current.panes) == 2)
    return window.current


def test_broken_characters_are_not_compiled_back_silently(broken_program, wait, database, answers):
    tab, before = broken_program, database.sources[BODY_KEY]
    assert "ký tự hỏng" in tab.status.text() and BROKEN in tab.editor.text()
    answers += [-1, 0]
    tab.execute()
    title, text, choices, careful = answers.asked[0]
    assert (title, choices, careful) == ("Mã có ký tự hỏng", ["Vẫn biên dịch"], True) and "2 ký tự hỏng" in text
    assert not tab.running and database.sources[BODY_KEY] == before
    for _ in range(2):      # đồng ý rồi thì không hỏi lại
        tab.execute()
        wait(lambda: not tab.running)
        assert "Đã biên dịch" in tab.status.text() and len(answers.asked) == 2


def test_no_question_when_the_characters_were_typed_again(broken_program, wait, database, answers):
    tab = broken_program
    tab.editor.setText(tab.editor.text().replace(BROKEN, "ổ"))
    tab.execute()
    wait(lambda: not tab.running)
    assert "Đã biên dịch" in tab.status.text() and "Tổng" in database.sources[BODY_KEY] and answers.asked == []
    tab.parts.setCurrentIndex(0)        # phần Spec vốn không hỏng
    tab.execute()
    wait(lambda: not tab.running)
    assert "Đã biên dịch package" in tab.status.text() and answers.asked == []


def test_broken_characters_and_another_database(broken_program, wait, answers, move_to):
    """Cả hai câu đều phải hỏi: mã có ký tự hỏng, và mã đến từ database khác."""
    move_to("PROD")
    answers += [0, -1]
    broken_program.execute()
    assert [title for title, *_ in answers.asked] == ["Mã có ký tự hỏng", "Khác kết nối"] and not broken_program.running


def test_new_code_may_hold_that_character(window, wait, answers):
    """Không đọc từ database thì không có bản gốc nào để mất."""
    tab = window.new_program(("PROCEDURE",))
    tab.editor.setText(f"create or replace procedure p is begin null; -- {BROKEN}\nend;")
    tab.execute()
    wait(lambda: not tab.running)
    assert answers.asked == []


def test_same_name_in_another_database_opens_its_own_tab(window, wait, program, move_to):
    window.edit_object(PACKAGE)
    assert window.current is program and window.tabs.count() == 1
    move_to("PROD")
    window.edit_object(PACKAGE)
    assert window.current is not program and window.tabs.count() == 2
    wait(lambda: len(window.current.panes) == 2)


def test_reconnecting_to_the_same_database_asks_nothing(window, wait, program, move_to, answers):
    move_to("UAT", use_sid=True)
    window.workspace.connect(Profile(name="EBS UAT", user="apps", host="uat.local", target="UAT", use_sid=True), "x", lambda: None, None)
    wait(lambda: not program.from_elsewhere)
    wait(lambda: not window.workspace.util.busy)
    program.execute()
    wait(lambda: not program.running)
    assert "Đã biên dịch" in program.status.text()


def test_spec_and_body_in_one_pane(window, wait, database, answers):
    """Phần đầu biên dịch xong mà phần sau lỗi: lần sau không được báo nhầm là người khác đã sửa."""
    tab = window.new_program(("PACKAGE",))
    spec = "create or replace package a as\n  procedure p;\nend;\n/\n"
    tab.editor.setText(spec + "create or replace package body khong_co as\nend;\n/\n")
    tab.execute()
    wait(lambda: not tab.running)
    assert ("APPS", "A", "PACKAGE") in database.sources and "ORA-00942" in tab.status.text()
    assert tab.editor.isModified()      # chưa xong thì vẫn là chưa lưu
    tab.editor.setText(spec + "create or replace package body a as\nend;\n/\n")
    tab.execute()
    wait(lambda: not tab.running)
    assert "Đã biên dịch package A, package body A" in tab.status.text() and not tab.editor.isModified()


def test_failure_shows_the_code_and_a_hint(window, wait):
    tab = window.new_program(("PROCEDURE",))
    tab.editor.setText("create or replace procedure khong_co is begin null; end;")
    tab.execute()
    wait(lambda: not tab.running)
    assert "ORA-00942" in tab.status.text() and "cấp quyền" in tab.status.text()


def test_not_a_program(window, database):
    tab = window.new_program(("PROCEDURE",))
    for text in ("select 1 from t", "", "create or replace procedure p is begin null; end;\nselect 1 from t;"):
        tab.editor.setText(text)
        tab.execute()
        assert "Cần bắt đầu bằng CREATE" in tab.status.text() and not tab.running
    assert not any("procedure" in sql.lower() for sql in database.log)


def test_missing_and_wrapped_source(window, wait, database):
    window.edit_object(DbObject("APPS", "KHONG_THAY", "PROCEDURE"))
    tab = window.current
    wait(lambda: tab.panes)
    assert "thiếu quyền hoặc không tồn tại" in tab.status.text()
    database.sources["APPS", "KIN", "PROCEDURE"] = "PROCEDURE kin wrapped\na000000\nabcd\n"
    window.edit_object(DbObject("APPS", "KIN", "PROCEDURE"))
    tab = window.current
    wait(lambda: tab.panes)
    assert "mã hóa" in tab.status.text() and tab.editor.isReadOnly()
    tab.pane.query.setText("a")
    tab.pane.replace_all()
    assert "chỉ xem" in tab.pane.message.text()


def test_source_that_cannot_be_read(window, wait, monkeypatch):
    from ssql.db import dictionary

    def refuse(*a):
        raise DbError("ORA-01031: insufficient privileges")

    monkeypatch.setattr(dictionary, "source", refuse)
    window.edit_object(PACKAGE)
    tab = window.current
    wait(lambda: tab.panes)
    assert "ORA-01031" in tab.status.text() and "không có quyền" in tab.status.text()


def test_clicking_an_error_goes_to_its_part(window, wait, program):
    program.parts.setCurrentIndex(1)
    program.editor.setText(program.editor.text().replace("RETURN NVL(l_total, 0);", "loi_o_day;"))
    program.execute()
    wait(lambda: not program.running)
    program.parts.setCurrentIndex(0)
    program.errors.itemClicked.emit(program.errors.item(0))
    assert program.parts.currentIndex() == 1 and program.editor.getCursorPosition() == (9, 4)


# --- File

@pytest.mark.parametrize("raw", [
    "select 'Đơn hàng' from dual".encode(), b"\xef\xbb\xbf" + "select 'Đơn hàng' from dual".encode(),
    "select 'Đơn hàng' from dual".encode("utf-16"), b"\xfe\xff" + "select 'Đơn hàng' from dual".encode("utf-16-be"),
])
def test_encodings(tmp_path, raw):
    path = tmp_path / "a.sql"
    path.write_bytes(raw)
    assert read_text(path) == "select 'Đơn hàng' from dual"


def test_old_vietnamese_encoding(tmp_path):
    path = tmp_path / "a.sql"
    path.write_bytes("select 'Đà Nẵng' from dual".encode("cp1258", "replace"))
    assert read_text(path).startswith("select 'Đà N")


def test_one_broken_byte_does_not_spoil_the_file(tmp_path):
    """File UTF-8 có một chữ bị cắt dở, ví dụ SQL_TEXT chép từ V$OPEN_CURSOR, thì phần còn lại vẫn phải đúng."""
    path = tmp_path / "a.sql"
    path.write_bytes("-- Tổng tiền đơn hàng\nselect 'Tiếng Vi".encode() + b"\xe1\xbb\nselect 1 from dual")
    assert read_text(path) == f"-- Tổng tiền đơn hàng\nselect 'Tiếng Vi{BROKEN}\nselect 1 from dual"
    path.write_bytes(bytes(byte for byte in range(0xA1, 0xFF)))     # TCVN3: chữ có dấu đều là một byte
    assert BROKEN not in read_text(path)
    path.write_bytes(b"")
    assert read_text(path) == ""


def test_opening_and_saving(window, tmp_path, answers):
    path = tmp_path / "bao_cao.sql"
    path.write_bytes(b"select 1\r\nfrom dual\r\n")
    window.open_path(str(path))
    tab = window.current
    assert isinstance(tab, SqlWindow) and tab.title == "bao_cao.sql" and tab.editor.text() == "select 1\nfrom dual\n"
    tab.editor.setText("select 2 from dual")
    window._refresh()
    assert window.tabs.tabText(0) == "bao_cao.sql •"
    window.save_action.trigger()
    assert path.read_text("utf-8") == "select 2 from dual" and window.tabs.tabText(0) == "bao_cao.sql"
    window.new_sql()
    window.open_path(str(tmp_path / "." / "bao_cao.sql"))
    assert window.current is tab and window.tabs.count() == 2


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_line_endings_of_a_file_are_kept(window, tmp_path, newline):
    """File lấy từ máy Windows mà lưu lại trên Linux thì không được đổi cả file, và ngược lại."""
    path = tmp_path / "a.sql"
    path.write_bytes(newline.join([b"select 1", b"  from dual", b""]))
    window.open_path(str(path))
    window.current.editor.append("-- x\n")
    window.save_action.trigger()
    assert path.read_bytes() == newline.join([b"select 1", b"  from dual", b"-- x", b""])
    tab = window.new_sql("a\nb")
    assert tab._write(str(tmp_path / "moi.sql")) and (tmp_path / "moi.sql").read_bytes() == f"a{os.linesep}b".encode()


def test_program_files(window, tmp_path, wait, program):
    path = tmp_path / "xx_order_pkg.pck"
    assert program._write(str(path))
    text = path.read_text("utf-8")
    assert text.count("\n/\n") == 2 and "PACKAGE BODY" in text
    window.open_path(str(path))
    assert window.current is program
    window.close_tab(window.tabs.indexOf(program))
    window.open_path(str(path))
    assert isinstance(window.current, ProgramWindow) and window.current is not program
    window.current.execute()
    wait(lambda: not window.current.running)
    assert "Đã biên dịch package XX_ORDER_PKG, package body XX_ORDER_PKG" in window.current.status.text()


def test_files_that_cannot_be_opened_or_written(window, tmp_path, monkeypatch):
    shown = []
    for module in (main_module, windows_module):
        monkeypatch.setattr(module, "show_error", lambda *a: shown.append(a[1]))
    window.open_path(str(tmp_path / "khong_co.sql"))
    assert shown == ["Không mở được file"] and window.tabs.count() == 0
    tab = window.new_sql("select 1")
    assert not tab._write(str(tmp_path / "khong_co" / "a.sql")) and shown[-1] == "Không lưu được file"
    assert tab.path is None and tab.editor.text() == "select 1"


def test_save_as_asks_for_a_name(window, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QFileDialog

    offered = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda parent, title, start, kinds: offered.append(start) or (str(tmp_path / "moi"), ""))
    tab = window.new_sql("select 1")
    window.save_action.trigger()
    assert (tmp_path / "moi.sql").read_text("utf-8") == "select 1" and tab.title == "moi.sql" and offered[0].endswith("sql_1.sql")
    window.new_sql("x").title = 'oracle/apps/Đơn hàng: "A*B"?'     # Windows không nhận các ký tự này trong tên file
    window.save_action.trigger()
    assert Path(offered[1]).parent == Path.home() and Path(offered[1]).name == "oracle_apps_đơn_hàng_a_b_.sql"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: ("", ""))
    assert not window.new_sql("x").save()


@pytest.mark.parametrize("answer, closed, saved", [(-1, False, False), (0, True, True), (1, True, False)])
def test_closing_a_changed_file(window, tmp_path, answers, answer, closed, saved):
    path = tmp_path / "a.sql"
    path.write_text("cu", "utf-8")
    window.open_path(str(path))
    window.current.editor.setText("moi")
    window.current.editor.setModified(True)
    answers.append(answer)
    window.close_tab(0)
    assert (window.tabs.count() == 0) == closed and (path.read_text("utf-8") == "moi") == saved


def test_tab_names_show_ampersands(window, tmp_path):
    path = tmp_path / "thu & chi.sql"
    path.write_text("select 1", "utf-8")
    window.open_path(str(path))
    assert window.tabs.tabText(0) == "thu && chi.sql"


# --- Rời kết nối

def test_leaving_stops_what_is_running(window, run, wait, database, answers):
    tab = run("select * from cham", finish=False)
    answers.append(-1)
    assert not window._leave("Thoát") and tab.running
    answers.append(0)
    assert window._leave("Thoát") and not tab.running
    assert "“SQL 1” đang chạy lệnh" in answers.asked[0][1]
    assert "ORA-01013" in tab.log.toPlainText()


def test_leaving_when_the_server_does_not_stop(window, run, wait, database, answers, monkeypatch):
    monkeypatch.setattr(main_module, "_STOP_WAIT", 0.2)
    monkeypatch.setattr("fake.FakeConnection.cancel", lambda self: None)
    tab = run("update /* cho_900 */ t set a = 1", finish=False)
    answers += [0, -1]
    assert not window._leave("Thoát")
    title, text, _, careful = answers.asked[1]
    assert "chưa dừng được" in text and careful
    wait(lambda: not tab.running)
    answers.append(0)       # lệnh chạy xong thì lại phải hỏi về thay đổi nó để lại
    assert window._leave("Thoát") and database.rollbacks == 1


def test_exit_asks_about_files_before_ending_the_transaction(window, run, tmp_path, database, answers):
    run("update t set a = 1")
    path = tmp_path / "a.sql"
    path.write_text("cu", "utf-8")
    window.open_path(str(path))
    window.current.editor.setText("moi")
    window.current.editor.setModified(True)
    answers.append(-1)
    assert not window.close() and database.commits == database.rollbacks == 0
    answers += [1, -1]
    assert not window.close() and database.commits == database.rollbacks == 0
    answers += [1, 0]
    assert window.close() and database.rollbacks == 1 and path.read_text("utf-8") == "cu"


def test_exit_when_drafts_cannot_be_saved(window, answers, monkeypatch):
    window.new_sql("chưa lưu")

    def full(drafts):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(window._drafts, "save", full)
    answers.append(-1)
    assert not window.close() and "No space left" in answers.asked[0][1]
    answers.append(0)
    assert window.close()


def test_disconnect_asks_first(window, run, database, answers):
    run("update t set a = 1")
    answers.append(-1)
    window.disconnect_action.trigger()
    assert window.workspace.is_connected
    answers.append(1)
    window.disconnect_action.trigger()
    assert not window.workspace.is_connected and database.commits == 1


def test_reconnecting_asks_about_a_private_session(window, run, wait, database, answers):
    """Phiên chung bị ngắt nhưng tab có phiên riêng vẫn sống và còn thay đổi."""
    window.workspace.settings.separate_sessions = True
    tab = window.new_sql()
    wait(lambda: tab.owns_session and not tab.running)
    run("update t set a = 1", tab=tab)
    answers += [0, 1]
    window.workspace.main.submit(lambda connection: connection.cursor().execute("select * from ngat_mang"))
    wait(lambda: len(answers.asked) == 2)
    assert [item[0] for item in answers.asked] == ["Mất kết nối", "Kết nối lại"]
    wait(lambda: window.workspace.is_connected and database.commits == 1)
    wait(lambda: tab.owns_session and not tab.running)


def test_closing_a_running_tab_is_refused(window, run, wait):
    tab = run("select * from cham", finish=False)
    window.close_tab(0)
    assert window.tabs.count() == 1 and "hãy dừng trước" in window.statusBar().currentMessage()
    window.stop_action.trigger()
    wait(lambda: not tab.running)


def test_message_colours_follow_the_theme(app):
    from ssql.ui import theme

    log = windows_module.MessageLog()
    log.write("lỗi", "error")
    log.write("nhỏ", "muted", stamp=False)
    theme.apply(app, "dark")
    first = log.document().begin()
    assert first.begin().fragment().charFormat().foreground().color().name() == theme.color("error")
    theme.apply(app, "light")
    assert first.begin().fragment().charFormat().foreground().color().name() == theme.color("error")
    discard(log)


def test_second_try_for_an_own_session_wins(window, wait, database):
    database.gate = threading.Event()
    tab = window.new_sql()
    logins = database.logins
    tab.use_own_session()
    tab.use_own_session()
    wait(lambda: database.logins == logins + 2)
    database.gate.set()
    wait(lambda: tab.owns_session and not tab.running)
    wait(lambda: database.open_connections == 3)        # chính, phụ và đúng một phiên riêng
