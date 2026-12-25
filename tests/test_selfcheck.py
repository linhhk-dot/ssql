"""Tự kiểm tra trên database thật: từng mục, báo cáo và hộp thoại."""

import re
import threading

import pytest

from conftest import discard
from fake_monitor import _QUERIES
from fake_selfcheck import HonestDatabase
from PyQt6.QtWidgets import QApplication
from ssql.db import monitor, selfcheck
from ssql.db.backend import ConnectSpec, DbError
from ssql.db.selfcheck import DENIED, OK, SKIPPED, WRONG, Outcome, judge, read_checks, report, write_checks
from ssql.ui.selfcheck import SelfCheckDialog


@pytest.fixture
def database():
    fake = HonestDatabase()
    yield fake
    assert fake.misuse == []


@pytest.fixture
def connection(database):
    return database.connect(ConnectSpec("apps", "x", "UAT"))


def attempt(connection, checks):
    """{tên mục: (kết quả, ghi chú)}"""
    found = {}
    for check in checks:
        try:
            found[check.name] = OK, check.run(connection)
        except Exception as error:
            found[check.name] = judge(error)
    return found


# --- Từng mục

def test_everything_passes_on_a_healthy_database(connection, database):
    found = attempt(connection, read_checks())
    assert {name: result for name, result in found.items() if result[0] != OK} == {}
    assert database.open_cursors == 0 and len(found) == len(read_checks()) > 70


def test_reading_part_never_writes(connection, database):
    attempt(connection, read_checks())
    assert {sql.split()[0].lower() for sql in database.log} == {"select", "begin", "declare"}
    assert database.commits == 0 and not connection.pending and database.monitor.commands == []
    blocks = " ".join(sql.lower() for sql in database.log if not sql.lower().lstrip().startswith("select"))
    assert not re.search(r"\b(insert|update|delete|merge|execute immediate|commit|create|drop|alter|truncate|grant)\b", blocks)


def test_every_monitoring_query_is_tried(connection):
    names = {check.name for check in read_checks() if check.group == selfcheck.MONITOR}
    queries = {name.lower() for name in _QUERIES.values()} - {"top_sql"}
    assert len(queries) > 40 and queries <= names and {f"top_sql theo {order}" for order in monitor.TOP_SQL_ORDERS} <= names


SPOILED = [
    ("chữ có dấu đi và về", "words", lambda rows: [tuple(text.encode("ascii", "replace").decode() for text in rows[0])]),
    ("chữ có dấu đầy cỡ cột", "full", lambda rows: [(rows[0][0][:1000], *rows[0][1:])]),
    ("chữ bị cắt giữa ký tự", "cut", lambda rows: [("",)]),
    ("chữ bị cắt giữa ký tự", "cut", lambda rows: UnicodeDecodeError("utf-8", b"A\xe1\xba", 1, 3, "unexpected end of data")),
    ("chữ bị cắt giữa ký tự", "binds", lambda values: values["chu"].setvalue(0, None) if "chu" in values else None),
    ("view", "view text", lambda rows: [("?",)]),
    ("các kiểu dữ liệu", "types", lambda rows: [(float(rows[0][0]), *rows[0][1:])]),
    ("đọc từng trang tới hết", "levels", lambda rows: rows[:-1] or [(1,)]),
    ("chỉ chỗ sai trong câu truy vấn", "position", lambda error: DbError(str(error), 1)),
    ("chỉ chỗ sai trong câu truy vấn", "position", lambda error: [(1,)]),
    ("dừng câu đang chạy", "endless", lambda work: [(1,)]),
    ("dừng câu đang chạy", "endless", lambda work: DbError("ORA-06550: line 1, column 1")),
    ("temp_files", "temp name", lambda rows: [("KHONG_CO",)]),
    ("DBMS_OUTPUT", "lines", lambda lines: lines[:100]),
    ("tham số vào và ra", "binds", lambda values: values["so"].setvalue(0, 2.4e19) if "so" in values else None),
    ("REF CURSOR và CLOB trả ra", "binds", lambda values: values["lon"].setvalue(0, "x" * 32767) if "lon" in values else None),
    ("chỉ chỗ sai trong khối", "block", lambda error: DbError(str(error).replace("line 3", "line 1"))),
    ("chỉ chỗ sai trong khối", "raise", lambda error: [(1,)]),
    ("chi tiết của bảng", "dual", lambda rows: []),
    ("synonym, package, tham số, gợi ý tên", "resolve", lambda rows: []),
    ("synonym, package, tham số, gợi ý tên", "procedures", lambda rows: rows[:1]),
    ("synonym, package, tham số, gợi ý tên", "arguments", lambda rows: rows[:1]),
    ("synonym, package, tham số, gợi ý tên", "names", lambda rows: []),
]


@pytest.mark.parametrize("name, what, change", SPOILED)
def test_wrong_answers_are_noticed(connection, database, name, what, change):
    """Một mục kiểm tra lúc nào cũng báo đúng thì vô dụng."""
    database.spoil = lambda asked, answer: change(answer) if asked == what else answer
    found = attempt(connection, [check for check in read_checks() if check.name == name])
    assert found[name][0] == WRONG and found[name][1]


@pytest.mark.parametrize("kind", ["package", "table"])
def test_objects_without_ddl_or_source(connection, database, monkeypatch, kind):
    from ssql.db import dictionary

    monkeypatch.setattr(dictionary, "source" if kind == "package" else "ddl", lambda *a: "")
    state, note = attempt(connection, [check for check in read_checks() if check.name == kind])[kind]
    assert state == WRONG and "rỗng" in note


def test_kinds_with_details_and_kinds_without_ddl(connection, monkeypatch):
    from ssql.db import dictionary

    wanted = {"database link": "3 chi tiết", "queue": "5 chi tiết", "job": "6 chi tiết", "java source": "DDL", "java class": "1 đối tượng"}
    checks = [check for check in read_checks() if check.name in wanted]
    found = attempt(connection, checks)
    assert found.keys() == wanted.keys() and all(state == OK and wanted[name] in note for name, (state, note) in found.items())
    asked, real = [], dictionary.ddl
    monkeypatch.setattr(dictionary, "ddl", lambda c, owner, name, kind: asked.append(name) or real(c, owner, name, kind))
    connection.database.objects[:] = [("DBMS_JOB$_104", "JOB", "VALID"), ("SYS_C001", "INDEX", "VALID")]
    attempt(connection, [check for check in read_checks() if check.name in ("job", "index")])
    assert asked == ["DBMS_JOB$_104"]       # job tạo bằng DBMS_JOB đều mang tên như vậy
    connection.database.objects[:] = [("T_THUONG", name.upper(), "VALID") for name in wanted]
    for name in dictionary.DETAILS.values():
        monkeypatch.setattr(dictionary, name, lambda *a: [])
    broken = {name for name, (state, note) in attempt(connection, checks).items() if state == WRONG and "chi tiết của T_THUONG" in note}
    assert broken == {"database link", "queue", "job"}


def test_cut_text_on_other_databases(connection, database):
    """Bộ ký tự một byte thì ba byte ấy là ba chữ; không có UTL_RAW thì không thử được."""
    name = "chữ bị cắt giữa ký tự"
    check = [item for item in read_checks() if item.name == name]
    assert attempt(connection, check)[name] == (OK, "hiện là A\ufffd")
    database.spoil = lambda asked, answer: [("Aáº",)] if asked == "cut" else answer
    assert attempt(connection, check)[name] == (OK, "hiện là Aáº")

    def drop_the_stub(asked, answer):       # Oracle thật: DBMS_OUTPUT bỏ luôn chữ cụt
        if asked == "binds" and connection.output:
            connection.output[:] = ["A"]
        return answer

    database.spoil = drop_the_stub
    assert attempt(connection, check)[name] == (OK, "hiện là A\ufffd")
    database.spoil = lambda asked, answer: DbError('ORA-00904: "UTL_RAW"."CAST_TO_VARCHAR2": invalid identifier') if asked == "cut" else answer
    assert attempt(connection, check)[name][0] == SKIPPED


def test_objects_that_oracle_keeps_to_itself(connection, monkeypatch):
    """View nội bộ của Oracle không có câu DDL: phải thử đối tượng khác rồi mới kết luận."""
    from ssql.db import dictionary
    from ssql.db.dictionary import DbObject

    names = [f"MVIEW_{number:02}" for number in range(40)]
    monkeypatch.setattr(dictionary, "list_objects", lambda connection, owner, kind: iter([[DbObject(owner, name, kind) for name in names]]))
    check = [item for item in read_checks() if item.name == "view"]
    asked = []

    def ddl(connection, owner, name, kind):
        asked.append(name)
        if name in refused:
            raise DbError(f'ORA-31603: object "{name}" of type VIEW not found in schema "SYSTEM"')
        return "CREATE VIEW"

    monkeypatch.setattr(dictionary, "ddl", ddl)
    refused = set(names[:20])
    assert "ghép từ ALL_VIEWS" in attempt(connection, check)["view"][1] and asked == ["MVIEW_00", "MVIEW_08", "MVIEW_16", "MVIEW_24"]
    refused = set(names)
    state, note = attempt(connection, check)["view"]
    assert state == WRONG and "MVIEW_32" in note and len(asked) == 4 + 5
    refused = set()
    monkeypatch.setattr(dictionary, "view_ddl", lambda *a: "")      # view của Oracle trong PDB
    assert re.search("ALL_VIEWS không cho xem mã", attempt(connection, check)["view"][1])


def test_long_lists_are_counted_to_the_end(connection, database, monkeypatch):
    from ssql.db import dictionary

    monkeypatch.setattr(dictionary, "PAGE", 3)
    database.objects += [(f"BANG_{number}", "TABLE", "VALID") for number in range(8)]
    check = [item for item in read_checks() if item.name == "table"]
    count = sum(kind == "TABLE" for _, kind, _ in database.objects)
    assert count > 8 and attempt(connection, check)["table"][1].startswith(f"{count} đối tượng, ")


def test_files_that_do_not_add_up(connection, database, monkeypatch):
    name = "datafile, tempfile của một tablespace"
    check = [item for item in read_checks() if item.name == name]
    assert attempt(connection, check)[name] == (OK, "4 datafile, 1 tempfile")
    real = monitor.tablespace_files
    monkeypatch.setattr(monitor, "tablespace_files", lambda connection, space, temporary: real(connection, space, temporary)[1:])
    assert "số file" in attempt(connection, check)[name][1]
    resized = lambda change: monkeypatch.setattr(monitor, "tablespace_files", lambda *asked: [
        row | {"bytes": row["bytes"] + change} for row in real(*asked)])
    resized(1024)       # file tự tăng cỡ giữa hai lần hỏi thì không phải lỗi
    assert attempt(connection, check)[name][0] == OK
    resized(-1024)
    assert "tổng cỡ file" in attempt(connection, check)[name][1]
    monkeypatch.setattr(monitor, "tablespaces", lambda connection: [])
    assert "không thấy tablespace thường" in attempt(connection, check)[name][1]


def test_slow_parts_are_told_apart(connection):
    notes = {name: note for name, (_, note) in attempt(connection, read_checks()).items()}
    assert re.fullmatch(r"\d+ đối tượng, DDL \d+\.\ds", notes["table"])
    assert re.fullmatch(r"\d+ cột \S+s, \d+ khóa \S+s, \d+ index \S+s, \d+ trigger \S+s", notes["chi tiết của bảng"])
    assert re.fullmatch(r"REF CURSOR \S+s, CLOB \S+s", notes["REF CURSOR và CLOB trả ra"])
    assert re.fullmatch(r"dừng sau \d\.\ds", notes["dừng câu đang chạy"])


def test_missing_rights_are_not_called_wrong(connection, database):
    database.monitor.denied = {"dba_data_files", "v$session"}
    found = attempt(connection, read_checks())
    assert found["file_totals"][0] == found["sessions"][0] == DENIED and "ORA-00942" in found["sessions"][1]
    assert found["parameters"][0] == OK


def test_no_statement_to_look_at(connection, monkeypatch):
    monkeypatch.setattr(monitor, "top_sql", lambda *a: [])
    found = attempt(connection, read_checks())
    assert found["sql_text"][0] == found["cursor_plan"][0] == SKIPPED


def test_mistakes_in_the_program_say_where():
    def broken(_):
        return {}["không có"]

    state, note = attempt(None, [selfcheck.Check("x", "x", broken)])["x"]
    assert state == WRONG and note.startswith("KeyError") and "test_selfcheck.py:" in note


# --- Phần ghi

def test_writing_part_cleans_up(connection, database):
    name = selfcheck.temporary_name()
    found = attempt(connection, write_checks(name))
    assert {item: result for item, result in found.items() if result[0] != OK} == {}
    assert database.tables == {} and not any(name in key[1] for key in database.sources) and not connection.pending
    touched = [sql for sql in database.log if re.match(r"\s*(create|drop|insert|alter|delete)", sql, re.I) and "plan_table" not in sql]
    assert touched and all(name in sql or sql == "alter system kill session '1999,78' immediate" for sql in touched)      # 1999,77 mới là phiên thật
    assert not any(re.match(r"drop tablespace", sql) for sql in touched)


def test_admin_commands_never_reach_anything_real(connection, database):
    """Mọi lệnh quản trị trong phần kiểm tra đều phải nhắm vào thứ không tồn tại."""
    attempt(connection, write_checks("SSQL_THU_ABC"))
    sent = [" ".join(sql.split()) for sql in database.log if re.match(r"\s*(alter|create tablespace)", sql)]
    assert len(sent) == 4 + 8 + 1 + 1
    for sql in sent:
        assert "'/ssql_khong_co/SSQL_THU_ABC.dbf'" in sql or sql == "alter system kill session '1999,78' immediate"
        assert not sql.startswith(("alter tablespace", "create tablespace")) or sql.split()[2] == "SSQL_THU_ABC"


@pytest.mark.parametrize("name, what", [
    ("lệnh thêm datafile, tempfile", "add file"), ("lệnh đổi cỡ, tự tăng cỡ file", "change file"),
    ("lệnh tạo tablespace", "create space"), ("lệnh ngắt phiên", "kill"),
])
def test_admin_commands_that_oracle_does_not_understand(connection, database, name, what):
    answer = DbError("ORA-02142: missing or invalid ALTER TABLESPACE option")
    database.spoil = lambda asked, usual: answer if asked == what else usual
    state, note = attempt(connection, write_checks("SSQL_THU_ABC"))[name]
    assert state == WRONG and "ORA-02142" in note and ("SSQL_THU_ABC" in note or "kill session" in note)     # có câu lệnh để dò
    answer = DbError("ORA-01031: insufficient privileges")
    assert attempt(connection, write_checks("SSQL_THU_ABC"))[name][0] == DENIED


def test_tablespace_created_by_accident_is_dropped(connection, database):
    database.spoil = lambda asked, usual: [(1,)] if asked == "create space" else usual
    assert "không báo lỗi" in attempt(connection, write_checks("SSQL_THU_ABC"))["lệnh tạo tablespace"][1]
    assert "drop tablespace SSQL_THU_ABC including contents and datafiles" in database.log


WRITE_SPOILED = [
    ("insert, rollback, commit", "rows", lambda rows: [(1, "?")]),
    ("Explain Plan", "xplan", lambda rows: [("Plan hash value: 1",)]),
    ("chỉ chỗ sai khi biên dịch package", "errors", lambda rows: [(line + 1, *rest) for line, *rest in rows]),
    ("chỉ chỗ sai khi biên dịch trigger", "errors", lambda rows: [(line + 3, *rest) for line, *rest in rows]),
    ("biên dịch và chạy package", "binds", lambda values: values["kq"].setvalue(0, None) if "kq" in values else None),
    ("biên dịch và chạy package", "members", lambda rows: []),
    ("tạo bảng", "create table", lambda work: DbError("ORA-01950: no privileges on tablespace 'USERS'")),
    ("xóa các đối tượng tạm", "drop", lambda work: DbError("ORA-00054: resource busy")),
    ("xóa các đối tượng tạm", "leftovers", lambda rows: [("SSQL_THU_X_T", "TABLE")]),
]


@pytest.mark.parametrize("name, what, change", WRITE_SPOILED)
def test_wrong_answers_in_the_writing_part(connection, database, name, what, change):
    database.spoil = lambda asked, answer: change(answer) if asked == what else answer
    found = attempt(connection, write_checks("SSQL_THU_ABC"))
    assert found[name][0] == WRONG
    if name == "tạo bảng":
        assert found["insert, rollback, commit"][0] == found["Explain Plan"][0] == SKIPPED
        assert found["xóa các đối tượng tạm"][0] == OK
    if what == "drop":
        assert "drop table SSQL_THU_ABC_T purge;" in found[name][1]


def test_source_that_differs_from_what_was_compiled(connection, database, monkeypatch):
    from ssql.db import dictionary

    monkeypatch.setattr(dictionary, "source", lambda *a: "package body khac")
    assert "không giống" in attempt(connection, write_checks("SSQL_THU_ABC"))["biên dịch và chạy package"][1]


def test_temporary_names_are_short_and_differ():
    names = {selfcheck.temporary_name() for _ in range(200)}
    assert len(names) > 190 and all(len(f"{name}_T") <= 30 for name in names)      # Oracle 11.2 chỉ cho 30 ký tự


# --- Báo cáo

def test_report_puts_problems_first():
    text = report("sSQL 1", [
        Outcome("A", "một", OK, "3 dòng", .04), Outcome("A", "hai", WRONG, "sai to", 1), Outcome("B", "ba", DENIED, "ORA-00942", 0),
        Outcome("B", "bốn", SKIPPED, "không có gì", 0),
    ], 2)
    assert text.splitlines()[1] == "Đạt 1, chưa đúng 1, thiếu quyền 1, bỏ qua 1, chưa chạy 2."
    assert text.index("hai: sai to") < text.index("ba: ORA-00942") < text.index("bốn: không có gì") < text.index("một (0.0s, 3 dòng)")
    assert "ĐẠT" not in report("x", [], 0)


# --- Hộp thoại

@pytest.fixture
def dialog(window, wait):
    dialog = SelfCheckDialog(window.workspace, window)
    dialog.show()
    yield dialog
    if dialog.running:
        dialog.stop()
        wait(lambda: not dialog.running, 20)
    discard(dialog)


def finish(dialog, wait):
    wait(lambda: not dialog.running, 25)
    return {item.name: item for item in dialog.outcomes}


def test_dialog_checks_everything(window, dialog, database, wait):
    logins, commits = database.logins, database.commits
    dialog.start_button.click()
    assert dialog.running and dialog.start_button.text() == "Dừng" and not dialog.copy_button.isEnabled()
    found = finish(dialog, wait)
    assert [item for item in found.values() if item.state != OK] == []
    assert {item.group for item in found.values()} == {
        selfcheck.CONNECTION, selfcheck.BLOCKS, selfcheck.BROWSER, selfcheck.MONITOR, selfcheck.PAGES}
    assert dialog.banner.text() == f"{len(found)} mục đúng." and dialog.banner._tone == "success"
    assert database.logins == logins + 1 and database.commits == commits
    wait(lambda: database.open_connections == 2 and database.open_cursors == 0)
    assert len(dialog.table.visible_rows()) == len(found)
    dialog.copy_button.click()
    text = QApplication.clipboard().text()
    assert text.startswith("sSQL ") and f"Đạt {len(found)}" in text and "uat.local" not in text


def test_dialog_with_the_writing_part(dialog, database, wait):
    assert dialog._name in "".join(item.text() for item in dialog.findChildren(type(dialog.progress)))
    dialog.write.setChecked(True)
    dialog.start()
    found = finish(dialog, wait)
    assert [item for item in found.values() if item.state != OK] == [] and found["xóa các đối tượng tạm"].state == OK
    assert database.tables == {} and dialog.banner._tone == "success"


@pytest.mark.parametrize("setting, value, reason", [("environment", "PROD", "PROD"), ("read_only", True, "chỉ đọc")])
def test_no_writing_on_production_or_read_only(window, wait, database, setting, value, reason):
    setattr(window.workspace.profile, setting, value)
    dialog = SelfCheckDialog(window.workspace, window)
    assert not dialog.write.isEnabled() and reason in dialog._refusal
    dialog.write.setChecked(True)
    dialog.start()
    found = finish(dialog, wait)
    assert selfcheck.WRITES not in {item.group for item in found.values()} and not dialog.write.isEnabled()
    discard(dialog)


def slow(database, what, seconds=5.0):
    """Câu ``what`` chạy tới khi bị ngắt."""
    waiting = threading.Event()

    def spoil(asked, answer):
        if asked != what or waiting.is_set():
            return answer
        waiting.set()
        connection = database.latest
        if connection.interrupt.wait(seconds):
            connection.interrupt.clear()
            return DbError("ORA-01013: user requested cancel of current operation")
        return answer

    real = type(database).connect

    def connect(spec):
        database.latest = real(database, spec)
        return database.latest

    database.connect = connect
    database.spoil = spoil
    return waiting


def test_stop_while_reading(dialog, database, wait):
    waiting = slow(database, "types")
    dialog.write.setChecked(True)
    dialog.start()
    wait(waiting.is_set)
    dialog.start_button.click()
    found = finish(dialog, wait)
    assert found["các kiểu dữ liệu"].state == SKIPPED and list(found)[-1] == "các kiểu dữ liệu"
    assert "mục chưa chạy" in dialog.banner.text() and dialog.banner._tone == "warning"
    assert not any("ssql_thu" in sql.lower() for sql in database.log)      # chưa ghi gì thì không có gì để dọn


def test_stop_while_writing_still_cleans(dialog, database, wait):
    waiting = slow(database, "xplan")
    dialog.write.setChecked(True)
    dialog.start()
    wait(waiting.is_set, 20)
    assert database.tables
    dialog.stop()
    found = finish(dialog, wait)
    assert found["Explain Plan"].state == SKIPPED and found["xóa các đối tượng tạm"].state == OK
    assert "biên dịch và chạy package" not in found and database.tables == {}


def test_closing_waits_for_the_cleanup(dialog, database, wait):
    waiting = slow(database, "xplan")
    dialog.write.setChecked(True)
    dialog.start()
    wait(waiting.is_set, 20)
    dialog.close()
    assert dialog.isVisible()
    wait(lambda: not dialog.isVisible(), 20)
    assert database.tables == {} and not dialog.running


def test_slow_check_does_not_hold_up_the_rest(dialog, database, wait):
    slow(database, "types")
    dialog.LIMIT = .3
    dialog.start()
    wait(lambda: any(item.name == "các kiểu dữ liệu" for item in dialog.outcomes), 20)
    dialog.LIMIT = 60
    found = finish(dialog, wait)
    assert "giây nên đã dừng" in found["các kiểu dữ liệu"].note and len(found) > 70
    assert "1 mục chưa đúng" in dialog.banner.text() and dialog.banner._tone == "error"


def test_connection_lost_while_reading(window, dialog, database, wait):
    database.spoil = lambda what, answer: DbError("DPY-4011: the database or network closed the connection") if what == "types" else answer
    dialog.start()
    found = finish(dialog, wait)
    assert list(found)[-1] == "các kiểu dữ liệu" and "Mất kết nối" in dialog.banner.text()
    assert window.workspace.is_connected        # phiên của người dùng không liên quan


def test_connection_lost_while_writing_cleans_with_another_session(dialog, database, wait):
    database.spoil = lambda what, answer: DbError("DPY-4011: the database or network closed the connection") if what == "xplan" else answer
    dialog.write.setChecked(True)
    logins = database.logins
    dialog.start()
    found = finish(dialog, wait)
    assert found["xóa các đối tượng tạm"].state == OK and database.tables == {} and database.logins == logins + 2


def test_leftovers_are_named_when_cleaning_is_impossible(dialog, database, wait):
    def spoil(what, answer):
        if what == "xplan":
            database.fail_connect = DbError("ORA-12541: TNS:no listener")
            return DbError("DPY-4011: the database or network closed the connection")
        return answer

    database.spoil = spoil
    dialog.write.setChecked(True)
    dialog.start()
    finish(dialog, wait)
    text = dialog.banner.text()
    assert "Không mở được phiên" in text and f"drop table {dialog._name}_T purge;" in text


def test_page_that_cannot_be_drawn(dialog, wait, monkeypatch):
    from ssql.ui import table
    from ssql.ui.monitor.sessions import SessionsPage

    monkeypatch.setattr(SessionsPage, "fill", lambda self, data: {}["thiếu cột"])
    real = table._Model.data

    def broken(self, index, role=0):
        if self.columns[0].key == "group_no" and role == 0:
            raise ValueError("lỗi lúc vẽ")
        return real(self, index, role)

    monkeypatch.setattr(table._Model, "data", broken)
    dialog.start()
    found = finish(dialog, wait)
    broken = {name for name, item in found.items() if item.group == selfcheck.PAGES and item.state == WRONG}
    assert broken == {SessionsPage.title, "Redo và Archive"}
    assert [row["verdict"] for row in dialog.table.visible_rows()[:3]] == ["Chưa đúng", "Chưa đúng", "Đúng"]      # mục hỏng lên đầu
    assert "KeyError" in found[SessionsPage.title].note and "ValueError: lỗi lúc vẽ" in found["Redo và Archive"].note


def test_no_session_to_be_had(dialog, database, wait):
    database.fail_connect = DbError("ORA-02391: exceeded simultaneous SESSIONS_PER_USER limit")
    dialog.start()
    finish(dialog, wait)
    assert "ORA-02391" in dialog.banner.text() and not dialog.copy_button.isEnabled()
    database.fail_connect = None
    dialog.start_button.click()
    assert finish(dialog, wait)


def test_menu_needs_a_connection(window, wait, monkeypatch):
    from ssql.ui import main as main_module

    opened = []
    monkeypatch.setattr(main_module, "ask", lambda dialog: opened.append(dialog) or discard(dialog))
    assert window.check_action.isEnabled()
    window.check_action.trigger()
    assert isinstance(opened[0], SelfCheckDialog)
    dialog = SelfCheckDialog(window.workspace, window)
    window.workspace.disconnect()
    assert not window.check_action.isEnabled()
    dialog.start()
    assert "Chưa kết nối" in dialog.banner.text() and not dialog.running
    discard(dialog)
