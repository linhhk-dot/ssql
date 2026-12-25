"""Chạy câu lệnh: con trỏ, biến bind, Explain Plan và lỗi giữa chừng."""

import datetime as dt
from decimal import Decimal

import pytest

from fake import FakeCursor
from ssql.core.splitter import DDL, DML, PLSQL, QUERY
from ssql.db import executor
from ssql.db.backend import DbError
from ssql.db.executor import Bind, execute, explain, parse_bind


@pytest.fixture
def connection(database):
    from ssql.db.backend import ConnectSpec

    return database.connect(ConnectSpec("apps", "x", "UAT"))


def test_pages_until_the_end(connection, database):
    rowset = execute(connection, "select * from t", QUERY, page=300).rowset
    assert len(rowset.rows) == 300 and rowset.has_more and database.open_cursors == 1
    while rowset.has_more:
        rowset.add(*rowset.read(300))
    assert len(rowset.rows) == 1000 and database.open_cursors == 0
    assert rowset.read(300) == ([], False)
    rowset.close()


def test_exact_page_needs_one_more_read(connection, database):
    rowset = execute(connection, "select * from vua_mot_trang", QUERY, page=200).rowset
    assert len(rowset.rows) == 200 and rowset.has_more
    rowset.add(*rowset.read(200))
    assert not rowset.has_more and database.open_cursors == 0


@pytest.mark.parametrize("sql, kind", [
    ("select * from khong_co", QUERY), ("update khong_co set a = 1", DML), ("begin raise_loi; end;", PLSQL), ("drop table khong_co", DDL),
])
def test_failure_leaves_no_cursor(connection, database, sql, kind):
    with pytest.raises(DbError):
        execute(connection, sql, kind)
    assert database.open_cursors == 0


def test_failing_close_does_not_hide_the_error(connection, database, monkeypatch):
    def broken(self):
        raise DbError("DPY-1001: not connected to database")

    monkeypatch.setattr(FakeCursor, "close", broken)
    with pytest.raises(DbError, match="ORA-00942"):
        execute(connection, "select * from khong_co", QUERY)
    assert execute(connection, "update t set a = 1", DML).rowcount == 3     # đã chạy xong thì không báo lỗi


def test_dml_counts_rows_and_never_commits(connection, database):
    result = execute(connection, "delete from t", DML)
    assert result.rowcount == 3 and connection.in_transaction() and database.commits == 0


def test_block_with_binds(connection):
    result = execute(connection, "begin :result := f(:p); dbms_output.put_line('xong'); end;", PLSQL,
                     binds=[Bind("RESULT", "NUMBER"), Bind("P", "DATE", "25/12/2026")])
    assert result.binds["RESULT"] == Decimal("1250000") and result.output == ["xong"]
    assert result.binds["P"] == dt.datetime(2026, 12, 25)


@pytest.mark.parametrize("bind, value", [
    (Bind("A"), None), (Bind("A", "VARCHAR2", " x "), " x "), (Bind("A", "NUMBER", " 1 250 000.5 "), Decimal("1250000.5")),
    (Bind("A", "DATE", "25/12/2026 08:05"), dt.datetime(2026, 12, 25, 8, 5)),
    (Bind("A", "DATE", "2026-12-25 23:59:59"), dt.datetime(2026, 12, 25, 23, 59, 59)),
    (Bind("A", "CURSOR", "gì cũng được"), None), (Bind("A", "CLOB", "dài"), "dài"),
])
def test_typed_values(bind, value):
    assert parse_bind(bind) == value


@pytest.mark.parametrize("bind", [Bind("A", "NUMBER", "1,5x"), Bind("A", "DATE", "31/02/2026"), Bind("A", "DATE", "hôm nay")])
def test_values_of_the_wrong_type(bind):
    with pytest.raises(ValueError, match="A: "):
        parse_bind(bind)


def test_bad_value_is_reported_before_anything_runs(connection, database):
    with pytest.raises(ValueError, match="không phải là số"):
        execute(connection, "update t set a = :a", DML, binds=[Bind("A", "NUMBER", "abc")])
    assert not connection.in_transaction() and database.open_cursors == 0


# --- Explain Plan

def test_explain_cleans_up_after_itself(connection, database):
    steps, text = explain(connection, "select * from t where a = :a and b = :b")
    assert steps[1].parent == 0 and steps[1].predicates.startswith("access: ") and "Plan hash" in text
    assert database.rollbacks == 1 and not connection.in_transaction() and database.open_cursors == 0
    assert not any("savepoint" in sql for sql in database.log)


def test_explain_keeps_what_the_user_has_not_committed(connection, database):
    execute(connection, "update t set a = 1", DML)
    explain(connection, "select * from t")
    order = [sql for sql in database.log if "savepoint" in sql or "explain plan" in sql or sql.startswith("update")]
    assert order == ["update t set a = 1", "savepoint ssql_plan", "explain plan set statement_id = 'SSQL' for select * from t",
                     "rollback to savepoint ssql_plan"]
    assert database.rollbacks == database.commits == 0 and connection.in_transaction()


@pytest.mark.parametrize("pending", [False, True])
def test_failed_explain_still_cleans_up(connection, database, pending):
    if pending:
        execute(connection, "update t set a = 1", DML)
    with pytest.raises(DbError, match="ORA-00942"):
        explain(connection, "select * from khong_co")
    assert connection.in_transaction() == pending and database.open_cursors == 0
    assert database.rollbacks == (0 if pending else 1)


def test_connection_lost_during_explain(connection, database, monkeypatch):
    def gone(self):
        raise DbError("DPY-1001: not connected to database")

    monkeypatch.setattr(type(connection), "rollback", gone)
    with pytest.raises(DbError, match="DPY-4011"):
        explain(connection, "select * from ngat_mang")


# --- DBMS_OUTPUT

@pytest.mark.parametrize("printed, chunks", [
    (0, [100]), (99, [100]), (100, [100, 1000]), (1099, [100, 1000]), (1100, [100, 1000, 1000]), (2500, [100, 1000, 1000, 1000]),
])
def test_long_output_is_read_in_chunks(connection, monkeypatch, printed, chunks):
    """Lượt đầu nhỏ, các lượt sau lớn: qua VPN mỗi lượt mất gần 0,1 giây. Mảng phải đủ chỗ cho số dòng xin về."""
    wanted = [f"dòng {number}" for number in range(printed)]
    connection.output = list(wanted)
    asked, sizes = [], []
    original, array_var = FakeCursor.execute, type(connection).array_var

    def chunked(self, sql, binds=None):
        if "get_lines" in sql:
            count = int(binds["b_count"].value)
            assert count == sizes[-1]
            asked.append(count)
            now, connection.output = connection.output[:count], connection.output[count:]
            binds["b_lines"].value, binds["b_count"].value = now, len(now)
            return
        original(self, sql, binds)

    monkeypatch.setattr(FakeCursor, "execute", chunked)
    monkeypatch.setattr(type(connection), "array_var", lambda self, cursor, count: sizes.append(count) or array_var(self, cursor, count))
    assert executor.read_output(connection) == wanted and asked == chunks
    assert sizes == sorted(set(chunks))     # không tạo lại mảng ở mỗi lượt


def test_output_has_a_limit(connection, monkeypatch):
    monkeypatch.setattr(executor, "OUTPUT_LIMIT", 1500)
    original = FakeCursor.execute

    def endless(self, sql, binds=None):
        if "get_lines" in sql:
            binds["b_lines"].value = ["x"] * int(binds["b_count"].value)
            return
        original(self, sql, binds)

    monkeypatch.setattr(FakeCursor, "execute", endless)
    assert len(executor.read_output(connection)) == 2100        # 100 + 1000 + 1000


class _Lob:
    def read(self):
        return "nội dung dài"


def test_clob_that_comes_back_as_a_locator(connection, monkeypatch):
    """Có loại biến trả về con trỏ LOB chứ không phải chữ."""
    real = type(connection).new_var

    def new_var(self, cursor, *a, **k):
        variable = real(self, cursor, *a, **k)
        if a and a[0] == "CLOB":
            variable.getvalue = _Lob
        return variable

    monkeypatch.setattr(type(connection), "new_var", new_var)
    result = execute(connection, "begin :c := p; end;", PLSQL, binds=[Bind("c", "CLOB")])
    assert result.binds["c"] == "nội dung dài"


def test_connection_lost_right_after_a_block(connection):
    """Khối đã chạy nhưng mất kết nối khi đọc output: đây là mất kết nối, không phải lỗi phụ cho qua được."""
    connection.output_error = DbError("DPY-4011: the database or network closed the connection")
    with pytest.raises(DbError, match="DPY-4011"):
        execute(connection, "begin null; end;", PLSQL)
