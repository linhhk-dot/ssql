"""Chạy câu lệnh và lấy kết quả. Mọi hàm ở đây chạy trên luồng nền của Session."""

from __future__ import annotations

import datetime as dt
import time
from contextlib import suppress
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from ..core.errors import is_connection_lost
from ..core.splitter import DDL, DML, PLSQL, QUERY
from .backend import Connection, DbError
from .dictionary import opened

OUTPUT_CHUNKS = (100, 1000)     # lượt đầu, các lượt sau: đa số khối in vài dòng, còn in nhiều thì đỡ số lần đi về
OUTPUT_LIMIT = 100_000


@dataclass
class RowSet:
    """Kết quả truy vấn, tải dần.

    RowSet giữ con trỏ và là nơi duy nhất đóng nó: driver báo DPY-1006 nếu đóng hai lần.
    ``read`` và ``close`` chạy trên luồng nền; giao diện chỉ gọi ``add``. Vì vậy ``has_more``
    chỉ đổi cùng lúc với ``rows``, không có lúc nào báo hết mà dòng cuối chưa vào.
    """

    columns: list[tuple[str, str]]      # (tên, kiểu)
    rows: list[tuple]
    cursor: Any = None
    has_more: bool = True

    def read(self, count: int) -> tuple[list[tuple], bool]:
        """(các dòng kế tiếp, còn nữa không). Hết dòng hoặc gặp lỗi thì con trỏ được đóng luôn."""
        if self.cursor is None:
            return [], False
        try:
            rows = [tuple(row) for row in self.cursor.fetchmany(count)]
        except Exception:
            with suppress(Exception):       # mất kết nối thì đóng cũng lỗi, đừng để nó che lỗi thật
                self.close()
            raise
        if len(rows) < count:
            self.close()
        return rows, self.cursor is not None

    def add(self, rows: list[tuple], has_more: bool) -> None:
        self.rows += rows
        self.has_more = has_more

    def close(self) -> None:
        cursor, self.cursor = self.cursor, None
        if cursor is not None:
            cursor.close()


@dataclass
class Result:
    kind: str
    elapsed: float
    rowcount: int = 0
    rowset: RowSet | None = None
    output: list[str] = field(default_factory=list)
    compiled_with_errors: bool = False
    binds: dict[str, Any] = field(default_factory=dict)


@dataclass
class Bind:
    name: str
    type: str = "VARCHAR2"
    value: str = ""


def _describe(cursor: Any) -> list[tuple[str, str]]:
    columns = []
    for item in cursor.description or []:
        kind = getattr(item[1], "name", str(item[1])).replace("DB_TYPE_", "")
        columns.append((item[0], kind))
    return columns


def open_rowset(cursor: Any, page: int) -> RowSet:
    rowset = RowSet(_describe(cursor), [], cursor)
    rowset.add(*rowset.read(page))
    return rowset


def parse_bind(bind: Bind) -> Any:
    """Đổi chữ người dùng nhập sang giá trị theo kiểu bind. Để trống là NULL."""
    text = bind.value
    if text == "" or bind.type == "CURSOR":
        return None
    if bind.type == "NUMBER":
        cleaned = text.strip().replace(" ", "")
        try:
            return Decimal(cleaned)
        except InvalidOperation:
            raise ValueError(f"{bind.name}: “{text}” không phải là số") from None
    if bind.type == "DATE":
        for pattern in ("%d/%m/%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
            try:
                return dt.datetime.strptime(text.strip(), pattern)
            except ValueError:
                continue
        raise ValueError(f"{bind.name}: ngày phải có dạng dd/mm/yyyy hoặc dd/mm/yyyy hh:mm:ss")
    return text


def execute(connection: Connection, sql: str, kind: str, *, page: int = 200,
            binds: list[Bind] | None = None) -> Result:
    cursor = connection.cursor()
    handed_over = False     # con trỏ đã giao cho RowSet
    started = time.perf_counter()
    try:
        if kind == QUERY:
            cursor.arraysize = page
            cursor.prefetchrows = page + 1
        elif kind == PLSQL:
            enable_output(connection)
        values = {bind.name: parse_bind(bind) for bind in binds or []}
        variables = {}
        if kind == PLSQL:
            # Chỉ PL/SQL mới có giá trị trả ra. Với SELECT/DML, biến chuỗi cỡ 32767
            # sẽ bị Oracle coi là LONG nên phải truyền thẳng giá trị.
            for bind in binds or []:
                variable = connection.new_var(cursor, bind.type)
                if values[bind.name] is not None:
                    variable.setvalue(0, values[bind.name])
                variables[bind.name] = variable
        try:
            if values:
                cursor.execute(sql, variables or values)
            else:
                cursor.execute(sql)
        except Exception as error:
            problem = connection.convert_error(error)
            if kind == PLSQL and isinstance(problem, DbError) and not is_connection_lost(str(problem)):
                # Đọc luôn phần đã in: vừa để dò lỗi, vừa để nó không lẫn vào lần chạy sau.
                problem.output = _after_block(connection, lambda: read_output(connection), lambda _: [])
            raise problem from None

        result = Result(kind, 0.0)
        if cursor.description:
            result.kind = QUERY
            handed_over = True
            result.rowset = open_rowset(cursor, page)
        elif kind == DML:
            result.rowcount = cursor.rowcount
        elif kind == DDL:
            result.compiled_with_errors = getattr(cursor, "warning", None) is not None
        for name, variable in variables.items():
            value = variable.getvalue()
            if hasattr(value, "fetchmany"):     # thủ tục có thể không mở con trỏ, ví dụ khi trả về trạng thái lỗi
                value = _after_block(
                    connection, lambda cursor=value: open_rowset(cursor, page),
                    lambda reason: f"(Không đọc được con trỏ: {reason})",
                )
            elif hasattr(value, "read"):
                value = value.read()
            result.binds[name] = value
        if kind == PLSQL:
            result.output = _after_block(
                connection, lambda: read_output(connection),
                lambda reason: [f"(Không đọc được DBMS_OUTPUT: {reason})"],
            )
        result.elapsed = time.perf_counter() - started
        return result
    finally:
        if not handed_over:
            with suppress(Exception):       # việc chính đã xong hoặc đã có lỗi riêng của nó
                cursor.close()


def enable_output(connection: Connection) -> None:
    with opened(connection) as cursor:
        cursor.execute("begin dbms_output.enable(null); end;")


def read_output(connection: Connection) -> list[str]:
    with opened(connection) as cursor:
        chunk, following = OUTPUT_CHUNKS
        lines = connection.array_var(cursor, chunk)
        count = connection.new_var(cursor, "NUMBER")
        collected: list[str] = []
        while len(collected) < OUTPUT_LIMIT:
            count.setvalue(0, chunk)
            cursor.execute("begin dbms_output.get_lines(:b_lines, :b_count); end;", {"b_lines": lines, "b_count": count})
            received = int(count.getvalue())
            collected += [line or "" for line in lines.getvalue()[:received]]
            if received < chunk:
                break
            if chunk != following:
                chunk = following
                lines = connection.array_var(cursor, chunk)
        return collected


def _after_block(connection: Connection, job, fallback) -> Any:
    """Một việc phụ sau khi khối PL/SQL đã chạy: việc này hỏng thì không được báo là khối lỗi."""
    try:
        return job()
    except Exception as error:
        problem = connection.convert_error(error)
        if is_connection_lost(str(problem)):
            raise problem from None
        return fallback(problem)


@dataclass
class PlanStep:
    id: int
    parent: int | None
    operation: str
    object_name: str
    cost: Any
    cardinality: Any
    bytes: Any
    predicates: str


_PLAN = """
select id, parent_id, operation || case when options is not null then ' ' || options end,
       case when object_owner is not null then object_owner || '.' end || object_name,
       cost, cardinality, bytes, access_predicates, filter_predicates
  from plan_table
 where statement_id = 'SSQL'
 order by id"""


def explain(connection: Connection, sql: str) -> tuple[list[PlanStep], str]:
    """Lập kế hoạch thực thi.

    EXPLAIN PLAN chỉ ghi vào PLAN_TABLE, xong thì bỏ phần ghi đó. Phiên đang có thay đổi chưa commit
    thì chỉ lùi về savepoint: rollback cả giao dịch là mất việc của người dùng.
    """
    kept = connection.in_transaction()
    if kept:
        _run(connection, "savepoint ssql_plan")
    try:
        _run(connection, "delete from plan_table where statement_id = 'SSQL'")
        with opened(connection) as cursor:
            cursor.prepare(f"explain plan set statement_id = 'SSQL' for {sql}")
            # Câu có biến bind vẫn lập được kế hoạch, chỉ cần gán NULL cho đủ biến.
            cursor.execute(None, {name: None for name in cursor.bindnames()})
        steps = []
        for row in _run(connection, _PLAN):
            predicates = [f"access: {row[7]}"] if row[7] else []
            predicates += [f"filter: {row[8]}"] if row[8] else []
            parent = None if row[1] is None else int(row[1])
            steps.append(PlanStep(int(row[0]), parent, row[2], row[3] or "", *row[4:7], "; ".join(predicates)))
        text = _run(connection, "select plan_table_output from table(dbms_xplan.display('PLAN_TABLE', 'SSQL', 'ALL'))")
        return steps, "\n".join(row[0] or "" for row in text)
    finally:
        with suppress(Exception):       # mất kết nối thì Oracle tự bỏ, đừng để lỗi này che lỗi thật
            _run(connection, "rollback to savepoint ssql_plan") if kept else connection.rollback()


def _run(connection: Connection, sql: str) -> list[tuple]:
    with opened(connection) as cursor:
        cursor.execute(sql)
        return cursor.fetchall() if cursor.description else []
