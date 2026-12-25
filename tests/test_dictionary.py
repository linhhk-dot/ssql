"""Đọc từ điển dữ liệu: ghép dòng trả về thành cột, khóa, trigger, tham số."""

import io
import re

import pytest

from ssql.db import dictionary
from ssql.db.backend import DbError
from ssql.db.dictionary import DbObject


class Canned:
    """Kết nối trả về lần lượt các kết quả cho sẵn."""
    username = "APPS"

    def __init__(self, *results):
        self.results, self.asked, self.open = list(results), [], 0

    def cursor(self):
        self.open += 1
        return self

    def execute(self, sql, binds):
        self.asked.append((sql, binds))

    def fetchall(self):
        found = self.results.pop(0)
        if isinstance(found, Exception):
            raise found
        return found

    def close(self):
        self.open -= 1


def test_constraints_are_grouped_by_name():
    connection = Canned([("PK", "P", "A"), ("PK", "P", "B"), ("UQ", "U", "C"), ("FK", "R", "D")])
    assert dictionary.constraints(connection, "ONT", "T") == [("PK", "PRIMARY KEY (A, B)"), ("UQ", "UNIQUE (C)"), ("FK", "FOREIGN KEY (D)")]
    assert connection.asked[0][1] == {"b_owner": "ONT", "b_name": "T"} and connection.open == 0


def test_indexes():
    connection = Canned([("ONT.I1", "UNIQUE", "A"), ("ONT.I2", "NONUNIQUE", "B"), ("ONT.I2", "NONUNIQUE", "C")])
    assert dictionary.indexes(connection, "ONT", "T") == [("ONT.I1", "UNIQUE (A)"), ("ONT.I2", "(B, C)")]


def test_triggers_may_belong_to_another_schema():
    assert dictionary.triggers(Canned([("APPS", "TRG", "ENABLED")]), "ONT", "T") == [DbObject("APPS", "TRG", "TRIGGER")]


def test_columns():
    row = ("A", "NUMBER", 22, 10, 2, 0, None, "N", None)
    column, = dictionary.columns(Canned([row]), "ONT", "T")
    assert (column.type, column.nullable, column.comment) == ("NUMBER(10,2)", False, "")


def test_first_overload_wins():
    connection = Canned([(77,)], [
        ("A", "NUMBER", "IN", None, None, None, "N", "1"), ("B", "TABLE", "IN/OUT", "APPS", "PKG", "T_TAB", "Y", "1"),
        ("A", "DATE", "IN", None, None, None, "N", "2"),
    ])
    first, second = dictionary.arguments(connection, "APPS", "PKG", "P")
    assert (first.name, first.data_type, first.has_default) == ("A", "NUMBER", False)
    assert (second.direction, second.type_name, second.has_default) == ("IN/OUT", "APPS.PKG.T_TAB", True)


def test_procedure_without_arguments_has_an_empty_row():
    assert dictionary.arguments(Canned([(77,)], [(None, None, "IN", None, None, None, "N", None)]), "APPS", None, "P") == []
    assert dictionary.arguments(Canned([(77,)], []), "APPS", None, "P") == []


@pytest.mark.parametrize("package, wanted", [("PKG", "PKG"), (None, "P")])
def test_arguments_are_looked_up_by_object_number(package, wanted):
    """Lọc theo tên thì trên EBS thật mất hơn một phút, và mọi việc khác của phiên phụ phải chờ theo."""
    connection = Canned([(77,)], [])
    dictionary.arguments(connection, "APPS", package, "P")
    (number, first), (sql, second) = connection.asked
    assert "from all_procedures" in number      # số trong ALL_OBJECTS sai với package của SYS khi database là PDB
    assert first == {"b_owner": "APPS", "b_name": wanted} and second == {"b_id": 77, "b_name": "P"}
    assert "where object_id = :b_id" in sql and "owner =" not in sql and "package_name" not in sql
    missing = Canned([])
    assert dictionary.arguments(missing, "APPS", package, "P") == [] and len(missing.asked) == 1


def test_arguments_of_a_package_with_two_numbers():
    """SYS.DBMS_STATS trong PDB: ALL_PROCEDURES cho cả số ở PDB lẫn số ở root, chỉ một số có tham số."""
    row = ("OWNNAME", "VARCHAR2", "IN", None, None, None, "N", None)
    for answers, asked in (([[], [row]], [2324, 13795]), ([[row]], [2324])):
        connection = Canned([(2324,), (13795,)], *answers)
        found, = dictionary.arguments(connection, "SYS", "DBMS_STATS", "GATHER_TABLE_STATS")
        assert found.name == "OWNNAME" and [binds["b_id"] for _, binds in connection.asked[1:]] == asked
    assert dictionary.arguments(Canned([(2324,), (13795,)], [], []), "SYS", "DBMS_STATS", "P") == []


def test_synonyms_lead_to_the_object():
    connection = Canned([("PUBLIC", "S", "SYNONYM", "VALID")], [("ONT", "T")], [("ONT", "T", "TABLE", "VALID")])
    assert dictionary.resolve(connection, "APPS", "S") == DbObject("ONT", "T", "TABLE")
    assert [re.search(r"from (\w+)", sql)[1] for sql, _ in connection.asked] == ["all_objects", "dba_synonyms", "all_objects"]


@pytest.mark.parametrize("code", ["ORA-00942", "ORA-01031"])
@pytest.mark.parametrize("user, wanted", [("APPS", "from user_synonyms where user = :b_owner"), ("XX_DEV", "from all_synonyms where owner = :b_owner")])
def test_synonyms_without_the_right_to_the_fast_view(code, user, wanted):
    """ALL_SYNONYMS chậm trên EBS nên chỉ hỏi khi user không được xem DBA_SYNONYMS và synonym là của schema khác."""
    connection = Canned([("APPS", "S", "SYNONYM", "VALID")], DbError(f"{code}: không được xem"), [("ONT", "T")],
                        [("ONT", "T", "TABLE", "VALID")])
    connection.username = user
    assert dictionary.resolve(connection, "APPS", "S") == DbObject("ONT", "T", "TABLE")
    (fast, first), (other, second) = connection.asked[1:3]
    assert "from dba_synonyms where owner = :b_owner" in fast and wanted in other and connection.open == 0
    assert first == second == {"b_owner": "APPS", "b_name": "S"}


def test_other_problems_with_the_fast_view_are_not_hidden():
    connection = Canned([("APPS", "S", "SYNONYM", "VALID")], DbError("DPY-4011: the database closed the connection"))
    with pytest.raises(DbError, match="DPY-4011"):
        dictionary.resolve(connection, "APPS", "S")


@pytest.mark.parametrize("target", [[], [(None, "T")]])
def test_synonym_over_a_link_stays_itself(target):
    connection = Canned([("APPS", "S", "SYNONYM", "VALID")], target)
    assert dictionary.resolve(connection, "APPS", "S").type == "SYNONYM"


def test_synonyms_in_a_circle_end():
    connection = Canned(*([("APPS", "S", "SYNONYM", "VALID")], [("APPS", "S")]) * 6)
    assert dictionary.resolve(connection, "APPS", "S").type == "SYNONYM"


def test_target_that_is_gone_or_invalid():
    connection = Canned([("APPS", "S", "SYNONYM", "VALID")], [("ONT", "T")], [])
    assert dictionary.resolve(connection, "APPS", "S").type == "SYNONYM"
    assert not dictionary.resolve(Canned([("APPS", "P", "PACKAGE", "INVALID")]), "APPS", "P").valid
    assert dictionary.resolve(Canned([]), "APPS", "P") is None


def test_ddl_from_a_clob():
    assert dictionary.ddl(Canned([(io.StringIO("\n  CREATE TABLE T\n"),)]), "APPS", "T", "MATERIALIZED VIEW") == "CREATE TABLE T"
    assert dictionary.ddl(Canned([(None,)]), "APPS", "T", "TABLE") == ""


REFUSED = DbError('ORA-31603: object "V" of type VIEW not found in schema "SYSTEM"\nORA-06512: at "SYS.DBMS_METADATA"')


def test_view_that_metadata_refuses_is_pieced_together():
    columns = [(name, "NUMBER", 22, None, None, 0, None, "Y", None) for name in ("A", "Ngày")]
    connection = Canned(REFUSED, [(" select 1, 2 from dual\n",)], columns)
    text = dictionary.ddl(connection, "SYSTEM", "V", "VIEW")
    assert text.startswith("-- Ghép từ ALL_VIEWS")
    assert text.endswith('\nCREATE OR REPLACE FORCE VIEW "SYSTEM"."V" ("A", "Ngày") AS\nselect 1, 2 from dual')
    assert connection.asked[1][1] == {"b_owner": "SYSTEM", "b_name": "V"} and connection.open == 0
    assert "V AS" not in text and '"V" AS\n' in dictionary.ddl(Canned(REFUSED, [("select 1 from dual",)], []), "SYSTEM", "V", "VIEW")


@pytest.mark.parametrize("kind, answers", [
    ("TABLE", [REFUSED]), ("VIEW", [REFUSED, []]), ("VIEW", [REFUSED, [(None,)]]), ("VIEW", [DbError("ORA-01013: user requested cancel")]),
])
def test_refusals_without_another_way_are_reported(kind, answers):
    connection = Canned(*answers)
    with pytest.raises(DbError) as caught:
        dictionary.ddl(connection, "SYSTEM", "V", kind)
    assert caught.value is answers[0] and connection.results == [] and connection.open == 0


def test_source_keeps_every_line():
    connection = Canned([("package p is\r\n",), (None,), ("end;",)])
    assert dictionary.source(connection, "APPS", "P", "PACKAGE") == "package p is\n\nend;"
    assert dictionary.is_wrapped("PACKAGE BODY p wrapped \na000") and not dictionary.is_wrapped("package p is\n-- wrapped")


@pytest.fixture
def packages(database, monkeypatch):
    """(kết nối giả, hàm đặt số package). Mỗi trang ba tên."""
    from types import SimpleNamespace

    monkeypatch.setattr(dictionary, "PAGE", 3)
    database.objects = []
    connection = database.connect(SimpleNamespace(user="apps", descriptor=""))
    return connection, lambda count: database.objects.extend((f"P{number:02}", "PACKAGE", "VALID") for number in range(count))


@pytest.mark.parametrize("count, sizes", [(0, [0]), (2, [2]), (3, [3, 0]), (7, [3, 3, 1]), (9, [3, 3, 3, 0])])
def test_objects_come_page_by_page(database, packages, count, sizes):
    connection, make = packages
    make(count)
    found = []
    for page in dictionary.list_objects(connection, "APPS", "PACKAGE"):
        found.append(page)
        assert database.open_cursors == (len(page) == dictionary.PAGE)      # trang cuối thì con trỏ đã đóng
    assert [len(page) for page in found] == sizes and database.open_cursors == 0
    assert [item for page in found for item in page] == [DbObject("APPS", f"P{number:02}", "PACKAGE") for number in range(count)]
    assert "rownum" not in database.log[-1] and "fetch first" not in database.log[-1]


def test_objects_left_half_read(database, packages):
    connection, make = packages
    make(7)
    pages = dictionary.list_objects(connection, "APPS", "PACKAGE")
    assert database.open_cursors == 0 and len(next(pages)) == 3 and database.open_cursors == 1
    pages.close()
    assert database.open_cursors == 0 and next(pages, None) is None


def test_objects_that_cannot_be_read(database, packages, monkeypatch):
    from fake import FakeCursor

    connection, make = packages
    make(7)
    pages = dictionary.list_objects(connection, "APPS", "PACKAGE")
    next(pages)

    def lost(self, count):
        raise DbError("DPY-4011: the database or network closed the connection")

    monkeypatch.setattr(FakeCursor, "fetchmany", lost)
    with pytest.raises(DbError, match="DPY-4011"):
        next(pages)
    assert database.open_cursors == 0


# --- Những loại mà ALL_OBJECTS không kể hết

@pytest.fixture
def everything(database):
    """(kết nối giả, hàm liệt kê một loại thành danh sách tên)."""
    from types import SimpleNamespace

    connection = database.connect(SimpleNamespace(user="apps", descriptor=""))
    listed = lambda kind, text="": [item for page in dictionary.list_objects(connection, "APPS", kind, text) for item in page]
    return connection, listed


@pytest.mark.parametrize("kind, view", [("DATABASE LINK", "db_links"), ("QUEUE", "queues")])
def test_links_and_queues_come_from_their_own_view(database, everything, kind, view):
    """Trên EBS UAT, user SYSTEM thấy 0 queue của APPS trong ALL_OBJECTS còn DBA_QUEUES thì có 22."""
    connection, listed = everything
    database.objects += [("KHO.CONGTY", kind, "VALID"), ("BAN_HANG", kind, "VALID")]
    assert listed(kind) == [DbObject("APPS", "BAN_HANG", kind), DbObject("APPS", "KHO.CONGTY", kind)]
    assert f"from dba_{view} " in database.log[-1] and [item.name for item in listed(kind, "kho")] == ["KHO.CONGTY"]
    for code, user, wanted in (("ORA-00942", "APPS", f"from user_{view} where user = :b_owner "), ("ORA-01031", "XX_DEV", f"from all_{view} where owner = :b_owner ")):
        database.refused = {f"dba_{view}": code}
        connection.username = user
        assert len(listed(kind)) == 2 and wanted in database.log[-1]
    database.refused = {view: "ORA-00942"}
    with pytest.raises(DbError, match="ORA-00942"):
        listed(kind)
    database.refused = {view: "ORA-03113"}
    before = len(database.log)
    with pytest.raises(DbError, match="ORA-03113"):
        listed(kind)
    assert len(database.log) == before + 1 and database.open_cursors == 0       # mất mạng thì không thử câu sau


def test_long_java_names(database, everything):
    _, listed = everything
    database.objects += [("/1f8a9c0b_Report", "JAVA CLASS", "INVALID"), ("Hello", "JAVA CLASS", "VALID"), ("bang.txt", "JAVA RESOURCE", "VALID")]
    database.java_names = {"/1f8a9c0b_Report": "oracle/apps/xx/OrderReport"}
    assert listed("JAVA CLASS") == [DbObject("APPS", "Hello", "JAVA CLASS"), DbObject("APPS", "oracle/apps/xx/OrderReport", "JAVA CLASS", False)]
    assert [item.name for item in listed("JAVA CLASS", "orderrep")] == ["oracle/apps/xx/OrderReport"]
    assert [item.name for item in listed("JAVA RESOURCE")] == ["bang.txt"] and listed("JAVA SOURCE") == []
    database.refused = {"dbms_java": "ORA-00904"}       # máy chủ không cho dùng gói này: thà hiện tên rút gọn
    assert [item.name for item in listed("JAVA CLASS")] == ["/1f8a9c0b_Report", "Hello"] and database.open_cursors == 0


def test_filter_ignores_case_of_quoted_names(database, everything):
    _, listed = everything
    database.objects.append(("Đơn hàng", "TABLE", "VALID"))
    assert [item.name for item in listed("TABLE", "đơn")] == ["Đơn hàng"]


def test_details_of_links_queues_and_jobs(database, everything):
    connection, _ = everything
    link = dictionary.link_details(connection, "APPS", "KHO")
    assert [name for name, _ in link] == ["User", "Nơi đến", "Tạo lúc"] and link[0][1] == "KHO_RO" and "HOST=kho.local" in link[1][1]
    database.details["db_links"] = [(None, "KHO", "01/12/2026 08:00")]      # link không ghi user: dùng user đang đăng nhập
    assert dictionary.link_details(connection, "APPS", "KHO")[:2] == [("User", "user đang đăng nhập"), ("Nơi đến", "KHO")]
    assert dictionary.queue_details(connection, "APPS", "Q") == [
        ("Bảng", "XX_ORDER_QT"), ("Loại", "NORMAL_QUEUE"), ("Cho gửi vào", "YES"), ("Cho lấy ra", "NO"), ("Số lần thử lại", "5")]
    assert dictionary.job_details(connection, "APPS", "J") == [
        ("Trạng thái", "SCHEDULED"), ("Việc", "begin xx_order_pkg.don_dep; end;"), ("Lịch", "FREQ=DAILY;BYHOUR=2"),
        ("Chạy lần tới", "26/12/2026 02:00:00"), ("Số lần chạy", "0"), ("Số lần lỗi", "0")]
    database.details = dict.fromkeys(database.details, [])      # vừa bị người khác xóa
    assert [getattr(dictionary, name)(connection, "APPS", "X") for name in dictionary.DETAILS.values()] == [[], [], []]


def test_columns_of_these_views_are_in_the_documentation(database, everything):
    from oracle_views import LATER, VIEWS

    connection, listed = everything
    for name in dictionary.DETAILS.values():
        getattr(dictionary, name)(connection, "APPS", "X")
    listed("DATABASE LINK"), listed("QUEUE")
    seen = set()
    for sql in database.log[-5:]:
        text = re.sub(r"'[^']*'|:\w+", " ", sql.lower())
        view = re.search(r"from dba_(\w+)", text)[1]
        words = set(re.findall(r"[a-z_]\w*", text)) - {
            "select", "from", "where", "and", "is", "null", "like", "order", "by", "nvl", "nvl2", "to_char", "upper", f"dba_{view}"}
        assert "owner" in words and words <= VIEWS[f"all_{view}"] - LATER, words - VIEWS[f"all_{view}"]
        seen.add(view)
    assert seen == {"db_links", "queues", "scheduler_jobs"}


def test_own_things_without_the_right_to_the_wide_views(database, everything):
    """View USER_… không có cột OWNER: nhắc tới cột này là hỏng cả nhánh với user thường."""
    connection, listed = everything
    database.refused = {"from dba_": "ORA-00942"}
    before = len(database.log)
    assert all(getattr(dictionary, name)(connection, "APPS", "X") for name in dictionary.DETAILS.values())
    listed("DATABASE LINK"), listed("QUEUE")
    asked = [sql for sql in database.log[before:] if "from dba_" not in sql]
    assert [re.search(r"from (\w+) where user = :b_owner ", sql)[1] for sql in asked] == [
        "user_db_links", "user_queues", "user_scheduler_jobs", "user_db_links", "user_queues"]
    assert not any(re.search(r"\bowner\b", sql) for sql in asked) and database.open_cursors == 0


@pytest.mark.parametrize("kind, name", [
    ("DATABASE LINK", "DB_LINK"), ("QUEUE", "AQ_QUEUE"), ("JOB", "PROCOBJ"), ("JAVA SOURCE", "JAVA_SOURCE"), ("MATERIALIZED VIEW", "MATERIALIZED_VIEW"),
])
def test_names_that_metadata_uses(kind, name):
    connection = Canned([("CREATE",)])
    dictionary.ddl(connection, "APPS", "X", kind)
    assert connection.asked[0][1] == {"b_type": name, "b_name": "X", "b_owner": "APPS"}


def test_queue_statement_can_be_run_as_it_is():
    """Nguyên dạng DBMS_METADATA trả về trên Oracle 19: thiếu dấu chấm phẩy ở cả lời gọi lẫn END."""
    from ssql.core.splitter import split

    raw = """
  BEGIN DBMS_AQADM.CREATE_QUEUE(
     Queue_name          => '"APPS"."XX_Q"',
     Queue_table         => '"APPS"."XX_QT"',
     Queue_type          =>  0,
     comment             => 'hàng đợi (thử) END')
  END
"""
    text = dictionary.ddl(Canned([(raw,)]), "APPS", "XX_Q", "QUEUE")
    assert text.startswith("BEGIN DBMS_AQADM.CREATE_QUEUE(") and text.endswith("comment             => 'hàng đợi (thử) END');\nEND;")
    assert len(split(text)) == 1
    whole = text.replace("END;", "END;\n")
    assert dictionary.ddl(Canned([(whole,)]), "APPS", "XX_Q", "QUEUE") == text      # bản Oracle nào viết đủ thì để nguyên
    assert dictionary.ddl(Canned([("create table t (a number) END",)]), "APPS", "T", "TABLE") == "create table t (a number) END"


def test_special_characters_in_a_prefix():
    connection = Canned([])
    dictionary.names_like(connection, "APPS", "A_B%C\\")
    assert connection.asked[0][1]["b_pattern"] == "A\\_B\\%C\\\\%"


@pytest.mark.parametrize("typed, pattern", [("", "%"), ("  ", "%"), ("ord", "%ORD%"), ("oe%", "OE%")])
def test_filter_pattern(typed, pattern):
    assert dictionary.like_pattern(typed) == pattern


def test_cursor_is_closed_when_a_query_fails():
    connection = Canned(RuntimeError("x"))
    with pytest.raises(RuntimeError):
        dictionary.schemas(connection)
    assert connection.open == 0
