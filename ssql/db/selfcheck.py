"""Tự kiểm tra trên database thật.

Mỗi mục gọi đúng hàm mà ứng dụng vẫn dùng rồi so với kết quả phải có. Bộ test của sSQL chạy với Oracle giả,
nên đây là cách biết ứng dụng có hợp với phiên bản Oracle và quyền của từng database hay không.

``read_checks`` chỉ đọc. ``write_checks`` tạo vài đối tượng tạm rồi xóa, chỉ dùng khi người dùng đồng ý riêng.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from ..core import admin, errors, splitter
from ..core.errors import CompileError
from ..core.export import format_value
from ..core.lexer import line_col
from ..core.splitter import DDL, DML, PLSQL, QUERY
from . import dictionary, executor, monitor
from .backend import Connection, DbError
from .executor import Bind, execute

OK, DENIED, WRONG, SKIPPED = "ok", "denied", "wrong", "skipped"
CONNECTION, BLOCKS, BROWSER, MONITOR, PAGES, WRITES = (
    "Kết nối và truy vấn", "PL/SQL", "Object Browser", "Truy vấn giám sát", "Trang giám sát", "Phần ghi",
)
WORDS = "Tiếng Việt: ắ ằ ẳ ẵ ặ ơ ư đ Đ"
_MISSING = "khong_co_ham_nay"       # tên không tồn tại, để xem lỗi có được chỉ đúng chỗ không
_NOWHERE = "/ssql_khong_co"         # thư mục không có trên máy chủ nào


class Wrong(Exception):
    """Chạy được nhưng kết quả không như phải có."""


class Skip(Exception):
    """Không có gì để thử."""


@dataclass(frozen=True)
class Check:
    group: str
    name: str
    run: Callable[[Connection], Any]        # trả về ghi chú, hoặc số liệu cho ``show``
    show: Callable[[Any], str | None] | None = None     # phần chạy trên luồng giao diện
    writes: bool = False
    cleans: bool = False                    # dọn dẹp: bấm Dừng giữa chừng thì vẫn phải chạy


@dataclass(frozen=True)
class Outcome:
    group: str
    name: str
    state: str
    note: str
    seconds: float


class _Laps:
    """Đo riêng từng phần của một mục, để biết phần nào chậm trên database thật."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._since = time.monotonic()

    def mark(self, name: str) -> None:
        now = time.monotonic()
        self._parts.append(f"{name} {now - self._since:.1f}s")
        self._since = now

    def __str__(self) -> str:
        return ", ".join(self._parts)


def _short(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 160 else f"{text[:160]}… ({len(text)} ký tự)"


def expect(found: Any, wanted: Any, what: str) -> None:
    if found != wanted:
        raise Wrong(f"{what}: phải là {_short(wanted)}, nhận được {_short(found)}")


def judge(error: Exception) -> tuple[str, str]:
    """(kết quả, lý do) của một mục gặp lỗi."""
    message = str(error).strip()
    if isinstance(error, Skip):
        return SKIPPED, message
    if errors.error_code(message) in monitor.NOT_ALLOWED:
        return DENIED, message
    if isinstance(error, (Wrong, DbError)):
        return WRONG, message
    place = error.__traceback__     # lỗi trong mã của sSQL: cần biết ở đâu
    while place and place.tb_next:
        place = place.tb_next
    where = f" ({Path(place.tb_frame.f_code.co_filename).name}:{place.tb_lineno})" if place else ""
    return WRONG, f"{type(error).__name__}: {message}{where}"


def report(about: str, outcomes: list[Outcome], left: int) -> str:
    """Văn bản để gửi cho người sửa lỗi: mục có vấn đề đứng trước, mục đạt chỉ còn tên."""
    count = {state: sum(item.state == state for item in outcomes) for state in (OK, WRONG, DENIED, SKIPPED)}
    lines = [about, f"Đạt {count[OK]}, chưa đúng {count[WRONG]}, thiếu quyền {count[DENIED]}, bỏ qua {count[SKIPPED]}, chưa chạy {left}."]
    for state, title in ((WRONG, "CHƯA ĐÚNG"), (DENIED, "THIẾU QUYỀN"), (SKIPPED, "BỎ QUA")):
        if count[state]:
            lines += ["", title, *(f"- {item.group} / {item.name}: {item.note}" for item in outcomes if item.state == state)]
    if count[OK]:
        lines += ["", "ĐẠT"]
        for group in dict.fromkeys(item.group for item in outcomes):
            names = [f"{item.name} ({item.seconds:.1f}s{', ' + item.note if item.note else ''})"
                     for item in outcomes if item.group == group and item.state == OK]
            if names:
                lines.append(f"- {group}: {'; '.join(names)}")
    return "\n".join(lines)


_READ: list[Check] = []


def _check(group: str, name: str):
    def add(run: Callable[[Connection], str | None]):
        _READ.append(Check(group, name, run))
        return run

    return add


def read_checks() -> list[Check]:
    return list(_READ)


def _query(connection: Connection, sql: str, *binds: Bind, page: int = 200) -> executor.RowSet:
    return execute(connection, sql, QUERY, page=page, binds=list(binds)).rowset


# --- Kết nối và truy vấn ----------------------------------------------------

@_check(CONNECTION, "phiên bản và bộ ký tự")
def _version(connection: Connection) -> str:
    rows = _query(connection, "select value from nls_database_parameters where parameter = 'NLS_CHARACTERSET'").rows
    return f"Oracle {connection.version}, driver {connection.driver}, {rows[0][0]}"


@_check(CONNECTION, "chữ có dấu đi và về")
def _words(connection: Connection) -> None:
    row, = _query(connection, f"select :b_words, '{WORDS}', to_clob('{WORDS}') from dual", Bind("b_words", "VARCHAR2", WORDS)).rows
    expect(tuple(row), (WORDS,) * 3, "chữ đọc về")


_FULL = {       # biểu thức -> số chữ phải đọc được
    "rpad('ắ', 1333, 'ắ')": 1333, "cast('ắắắ' as varchar2(3 char))": 3, "cast('ắắ' as varchar2(6 byte))": 2,
    "cast('ắ' as char(1 char))": 1, "substr('ắắắắ', 2, 3)": 3,
}


@_check(CONNECTION, "chữ có dấu đầy cỡ cột")
def _full_width(connection: Connection) -> None:
    """Cỡ cột tính theo byte hay theo ký tự thì chữ cũng phải về đủ, không bị cắt."""
    row, = _query(connection, "select " + ", ".join(f"{value} c{i}" for i, value in enumerate(_FULL)) + " from dual").rows
    expect([len(text or "") for text in row], list(_FULL.values()), "số chữ đọc về")


_CUT = "utl_raw.cast_to_varchar2(hextoraw('41E1BA'))"        # chữ A rồi hai byte đầu của một chữ có dấu


@_check(CONNECTION, "chữ bị cắt giữa ký tự")
def _cut_words(connection: Connection) -> str:
    """Oracle cắt vài cột V$ theo byte, có khi trúng giữa một chữ có dấu: vẫn phải đọc được phần còn lại."""
    block = f"begin\n  :chu := {_CUT};\n  dbms_output.put_line({_CUT});\n  open :rc for select {_CUT} c from dual;\nend;"
    try:
        found = {"cột": _query(connection, f"select {_CUT} c from dual").rows[0][0]}
        result = execute(connection, block, PLSQL, binds=[Bind("chu", "VARCHAR2"), Bind("rc", "CURSOR")])
    except DbError as error:
        if "UTL_RAW" in str(error):
            raise Skip("user này không dùng được UTL_RAW") from None
        raise
    found |= {"tham số ra": result.binds["chu"], "DBMS_OUTPUT": "".join(result.output)}
    rows = getattr(result.binds["rc"], "rows", None)
    found["REF CURSOR"] = rows[0][0] if rows else result.binds["rc"]
    # Bộ ký tự một byte thì hai byte sau là hai chữ. DBMS_OUTPUT của Oracle tự bỏ chữ cụt ở cuối dòng.
    wrong = {name: text for name, text in found.items() if not re.fullmatch("A.{0,2}", text or "")}
    if wrong:
        raise Wrong("; ".join(f"{name}: {_short(text)}" for name, text in wrong.items()))
    return f"hiện là {found['cột']}"


_VALUES = {     # biểu thức -> chữ phải hiện trên lưới kết quả
    "99999999999999999999999999999999999999": "9" * 38,
    "0.1": "0.1",
    "-1234.5": "-1234.5",
    "cast(7 as number(5))": "7",
    "to_binary_double(1.5)": "1.5",
    "to_date('2026-12-24 13:45:09', 'YYYY-MM-DD HH24:MI:SS')": "24/12/2026 13:45:09",
    "to_date('2026-12-24', 'YYYY-MM-DD')": "24/12/2026",
    "to_timestamp('2026-12-24 13:45:09.123456', 'YYYY-MM-DD HH24:MI:SS.FF6')": "24/12/2026 13:45:09.123456",
    "to_timestamp_tz('2026-12-24 13:45:09 +07:00', 'YYYY-MM-DD HH24:MI:SS TZH:TZM')": "24/12/2026 13:45:09",
    "numtodsinterval(3661, 'SECOND')": "+00 01:01:01",
    "numtoyminterval(14, 'MONTH')": "+01-02",
    "hextoraw('DEADBEEF')": "DEADBEEF",
    "to_nchar('abc')": "abc",
    "cast(null as varchar2(10))": "",
}


@_check(CONNECTION, "các kiểu dữ liệu")
def _types(connection: Connection) -> str:
    row, = _query(connection, "select " + ", ".join(f"{value} c{i}" for i, value in enumerate(_VALUES)) + " from dual").rows
    wrong = [f"{value} phải hiện “{wanted}”, nhận được “{format_value(found)}”"
             for (value, wanted), found in zip(_VALUES.items(), row, strict=True) if format_value(found) != wanted]
    if wrong:
        raise Wrong("; ".join(wrong))
    return f"{len(_VALUES)} kiểu"


@_check(CONNECTION, "đọc từng trang tới hết")
def _pages(connection: Connection) -> None:
    for total, page in ((1000, 200), (200, 200), (0, 200)):     # hết giữa trang, hết đúng cuối trang, không có dòng nào
        rowset = _query(connection, f"select level n from dual where {total} > 0 connect by level <= {total}", page=page)
        while rowset.has_more:
            rowset.add(*rowset.read(300))
        expect([int(row[0]) for row in rowset.rows], list(range(1, total + 1)), f"{total} dòng")
    _query(connection, "select level n from dual connect by level <= 1000", page=10).close()       # bỏ dở giữa chừng


@_check(CONNECTION, "chỉ chỗ sai trong câu truy vấn")
def _query_position(connection: Connection) -> None:
    sql = "select 'chữ đ' x, khong_co_cot\n  from dual"
    try:
        _query(connection, sql)
    except DbError as error:
        expect(error.code, "ORA-00904", "mã lỗi")
        expect(errors.char_offset(sql, error.offset or 0), sql.index("khong_co_cot"), "vị trí lỗi")
    else:
        raise Wrong("Oracle không báo lỗi")


@_check(CONNECTION, "dừng câu đang chạy")
def _stop_button(connection: Connection) -> str:
    """Như nút Dừng: lệnh dừng gửi từ luồng khác, xong rồi phiên vẫn phải dùng tiếp được."""
    def press() -> None:
        with suppress(Exception):
            connection.cancel()

    wait = 0.5
    button = threading.Timer(wait, press)
    started = time.monotonic()
    button.start()
    try:
        execute(connection, "declare\n  het date := sysdate + 15 / 86400;\nbegin\n  while sysdate < het loop\n    null;\n  end loop;\nend;", PLSQL)
    except DbError as error:
        expect(error.code, "ORA-01013", "mã lỗi")
    else:
        raise Wrong("lệnh dừng không có tác dụng")
    finally:
        button.cancel()
    seconds = time.monotonic() - started - wait
    expect(int(_query(connection, "select level n from dual connect by level <= 1").rows[0][0]), 1, "câu chạy sau khi dừng")
    return f"dừng sau {max(0, seconds):.1f}s"


# --- PL/SQL -----------------------------------------------------------------

@_check(BLOCKS, "DBMS_OUTPUT")
def _output(connection: Connection) -> str:
    block = (f"begin\n  dbms_output.put_line('{WORDS}');\n  dbms_output.put_line('');\n"
             "  dbms_output.put_line(rpad('x', 20000, 'x'));\n  for i in 1 .. 250 loop\n    dbms_output.put_line(i);\n  end loop;\nend;")
    found = execute(connection, block, PLSQL).output
    expect(found, [WORDS, "", "x" * 20000, *map(str, range(1, 251))], "các dòng in ra")
    return f"{len(found)} dòng"


@_check(BLOCKS, "tham số vào và ra")
def _binds(connection: Connection) -> None:
    block = "begin :so := :so * 2; :chu := :chu || ' đủ'; :ngay := :ngay + 1; :rong := null; end;"
    found = execute(connection, block, PLSQL, binds=[
        Bind("so", "NUMBER", "12345678901234567890.5"), Bind("chu", "VARCHAR2", WORDS), Bind("ngay", "DATE", "31/12/2026"), Bind("rong", "VARCHAR2", "x"),
    ]).binds
    expect({name: format_value(value) for name, value in found.items()},
           {"so": "24691357802469135781", "chu": f"{WORDS} đủ", "ngay": "01/01/2027", "rong": ""}, "giá trị trả ra")


@_check(BLOCKS, "REF CURSOR và CLOB trả ra")
def _cursor_and_clob(connection: Connection) -> str:
    laps = _Laps()
    found = execute(connection, "begin\n  open :rc for select level n from dual connect by level <= 5;\nend;", PLSQL, binds=[Bind("rc", "CURSOR")]).binds
    expect([int(row[0]) for row in found["rc"].rows], [1, 2, 3, 4, 5], "dòng trong REF CURSOR")
    laps.mark("REF CURSOR")
    block = "declare\n  c clob := rpad('x', 30000, 'x');\nbegin\n  dbms_lob.append(c, rpad('y', 30000, 'y'));\n  :lon := c;\nend;"
    found = execute(connection, block, PLSQL, binds=[Bind("lon", "CLOB")]).binds
    expect(found["lon"], "x" * 30000 + "y" * 30000, "CLOB")
    laps.mark("CLOB")
    return str(laps)


@_check(BLOCKS, "chỉ chỗ sai trong khối")
def _block_position(connection: Connection) -> None:
    for block, position in (
        (f"begin\n  null;\n  {_MISSING};\nend;", (2, 2)),                                                 # lỗi biên dịch khối
        ("begin\n  dbms_output.put_line('trước');\n  raise_application_error(-20001, 'thử');\nend;", (2, 0)),   # lỗi lúc chạy
    ):
        try:
            execute(connection, block, PLSQL)
        except DbError as error:
            expect([(item.line, item.column) for item in errors.block_errors(str(error), 0)][:1], [position], "vị trí lỗi")
            expect(getattr(error, "output", []), ["trước"] if "trước" in block else [], "phần đã in trước khi lỗi")
        else:
            raise Wrong("Oracle không báo lỗi")


# --- Object Browser ---------------------------------------------------------

@_check(BROWSER, "database, schema")
def _places(connection: Connection) -> str:
    dictionary.whereabouts(connection)
    found = dictionary.schemas(connection)
    if connection.username not in found:
        raise Wrong("không thấy schema của chính mình")
    return f"{len(found)} schema"


_TRIES = 5


def _with_ddl(connection: Connection, found: list[dictionary.DbObject]) -> dictionary.DbObject | None:
    """Một đối tượng lấy được câu DDL. Đối tượng Oracle tự sinh hoặc dùng nội bộ thì không có câu CREATE riêng.

    Trừ queue và job: AQ$_…_E hay DBMS_JOB$_… (việc tạo bằng DBMS_JOB) vẫn có câu lệnh như thường.
    """
    usual = [item for item in found if item.valid and (
        item.type in dictionary.DETAILS or "$" not in item.name and not item.name.startswith("SYS_"))]
    samples = usual[:: max(1, len(usual) // _TRIES)][:_TRIES]       # rải đều, vì đối tượng nội bộ thường có tên gần nhau
    for sample in samples:
        try:
            text = dictionary.ddl(connection, sample.owner, sample.name, sample.type)
        except Exception as error:
            if dictionary.NO_DDL in str(error) and sample is not samples[-1]:
                continue
            raise
        if not text:
            raise Wrong(f"câu DDL của {sample.name} rỗng")
        return sample
    return None


def _list(connection: Connection, kind: str) -> list[dictionary.DbObject]:
    return [item for page in dictionary.list_objects(connection, connection.username, kind) for item in page]


def _objects(kind: str) -> Callable[[Connection], str]:
    def run(connection: Connection) -> str:
        found = _list(connection, kind)
        laps = _Laps()
        sample = _with_ddl(connection, found) if kind not in dictionary.WITHOUT_DDL else None
        if sample is None:
            return f"{len(found)} đối tượng"
        laps.mark("DDL")
        if kind in dictionary.DETAILS:
            details = getattr(dictionary, dictionary.DETAILS[kind])(connection, sample.owner, sample.name)
            if not details:
                raise Wrong(f"không đọc được chi tiết của {sample.name}")
            laps.mark(f"{len(details)} chi tiết")
        if kind in dictionary.SOURCE_TYPES and not dictionary.source(connection, sample.owner, sample.name, kind):
            raise Wrong(f"mã nguồn của {sample.name} rỗng")
        if kind == "VIEW":      # cách dự phòng khi DBMS_METADATA từ chối
            text = dictionary.view_ddl(connection, sample.owner, sample.name)
            if text and not re.search(r"^CREATE .* AS\n.*\bselect\b", text, re.S | re.I | re.M):
                raise Wrong(f"câu ghép từ ALL_VIEWS không phải CREATE VIEW: {_short(text)}")
            laps.mark("ghép từ ALL_VIEWS" if text else "ALL_VIEWS không cho xem mã")    # view của Oracle trong PDB
        if kind in ("PACKAGE", "PROCEDURE", "FUNCTION"):        # schema của user mới lớn, đối tượng của SYS thì lúc nào cũng nhanh
            package = sample.name if kind == "PACKAGE" else None
            members = dictionary.package_members(connection, sample.owner, package) if package else [sample.name]
            count = len(dictionary.arguments(connection, sample.owner, package, members[0])) if members else 0
            laps.mark(f"{count} tham số")
        return f"{len(found)} đối tượng, {laps}"

    return run


_READ += [Check(BROWSER, kind.lower(), _objects(kind)) for kind in dictionary.OBJECT_TYPES]


@_check(BROWSER, "chi tiết của bảng")
def _table_details(connection: Connection) -> str:
    expect([(item.name, item.type) for item in dictionary.columns(connection, "SYS", "DUAL")], [("DUMMY", "VARCHAR2(1)")], "cột của DUAL")
    tables = _list(connection, "TABLE")
    owner, name = (tables[0].owner, tables[0].name) if tables else ("SYS", "DUAL")
    laps = _Laps()
    for what, read in (("cột", dictionary.columns), ("khóa", dictionary.constraints), ("index", dictionary.indexes),
                       ("trigger", dictionary.triggers)):
        laps.mark(f"{len(read(connection, owner, name))} {what}")
    return str(laps)


@_check(BROWSER, "synonym, package, tham số, gợi ý tên")
def _package_details(connection: Connection) -> str:
    laps = _Laps()
    found = dictionary.resolve(connection, connection.username, "DBMS_OUTPUT")
    expect(found and (found.owner, found.name, found.type), ("SYS", "DBMS_OUTPUT", "PACKAGE"), "synonym DBMS_OUTPUT")
    laps.mark("synonym")
    if "PUT_LINE" not in dictionary.package_members(connection, "SYS", "DBMS_OUTPUT"):
        raise Wrong("không thấy PUT_LINE trong DBMS_OUTPUT")
    laps.mark("package")
    arguments = dictionary.arguments(connection, "SYS", "DBMS_OUTPUT", "GET_LINE")
    expect([(item.name, item.direction) for item in arguments], [("LINE", "OUT"), ("STATUS", "OUT")], "tham số của GET_LINE")
    laps.mark("tham số")
    if "DBMS_OUTPUT" not in [item.name for item in dictionary.names_like(connection, "SYS", "DBMS_OUTP")]:
        raise Wrong("gợi ý tên không có DBMS_OUTPUT")
    laps.mark("gợi ý tên")
    return str(laps)


# --- Giám sát ---------------------------------------------------------------

# Những câu mà database nào cũng phải có dòng trả về; trống là câu truy vấn hoặc giá trị thử chưa đúng.
_NEVER_EMPTY = {
    "INSTANCE", "DATABASE", "COUNTERS", "HOST", "SESSION_COUNTS", "SGA", "PGA", "PROCESS_COUNT", "SETTINGS", "SESSIONS", "PROCESSES",
    "MYSELF", "SESSION_STATS", "TABLESPACES", "FILE_TOTALS", "DATA_FILES", "TEMP_FILES", "FILE_SETTINGS", "FILE_COUNT", "REDO_GROUPS",
    "PARAMETERS",
}


def _sample(connection: Connection, name: str, sql: str) -> Any:
    """Giá trị thử cho một bind của các câu giám sát."""
    if name == "name" and "dba_temp_files" in sql:
        return _query(connection, "select min(tablespace_name) from dba_temp_files").rows[0][0]
    if name == "sid":
        return int(_query(connection, "select sys_context('userenv', 'sid') from dual").rows[0][0])
    if name == "sql_id":
        busiest = monitor.top_sql(connection, next(iter(monitor.TOP_SQL_ORDERS)), 1440, 1)
        if not busiest:
            raise Skip("không có câu SQL nào để thử")
        return busiest[0]["sql_id"]
    return {"name": "SYSTEM", "least": 0, "days": 6, "hours": 24, "child": 0}[name]


def _monitoring(name: str, sql: str) -> Callable[[Connection], str]:
    def run(connection: Connection) -> str:
        binds = {bind: _sample(connection, bind, sql) for bind in dict.fromkeys(re.findall(r":b_(\w+)", sql))}
        found = len(monitor.select(connection, sql, **binds))
        if not found and name in _NEVER_EMPTY:
            raise Wrong("0 dòng, phải có ít nhất một dòng")
        return f"{found} dòng"

    return run


@_check(MONITOR, "datafile, tempfile của một tablespace")
def _files(connection: Connection) -> str:
    counts, spaces = [], [row for row in monitor.tablespaces(connection) if row["bytes"]]
    for temporary in (False, True):
        space = max((row for row in spaces if (row["contents"] == "TEMPORARY") == temporary), key=lambda row: row["files"], default=None)
        if space is None:
            raise Wrong(f"không thấy tablespace {'tạm' if temporary else 'thường'} nào")
        found = monitor.tablespace_files(connection, space["name"], temporary)
        expect(len(found), space["files"], f"số file của {space['name']}")
        total = sum(row["bytes"] or 0 for row in found)
        if total < space["bytes"]:      # lớn hơn thì được: file có thể vừa tự tăng cỡ giữa hai lần hỏi
            raise Wrong(f"tổng cỡ file của {space['name']}: phải từ {space['bytes']} trở lên, nhận được {total}")
        counts.append(len(found))
    return "{} datafile, {} tempfile".format(*counts)


_READ += [
    Check(MONITOR, name.lower(), _monitoring(name, sql)) for name, sql in vars(monitor).items()
    if name.isupper() and isinstance(sql, str) and sql.startswith("\nselect") and name != "TOP_SQL"
] + [
    Check(MONITOR, f"top_sql theo {order}", lambda connection, order=order: f"{len(monitor.top_sql(connection, order, 1440))} dòng")
    for order in monitor.TOP_SQL_ORDERS
]


# --- Phần ghi ---------------------------------------------------------------

_PACKAGE = """create or replace package {name} as
  function tinh(p number) return number;
end;
/
-- chú thích có dấu nằm giữa hai phần
create or replace
package body {name} as
  function tinh(p number) return number is
  begin
    return {call}(p);
  end;
end;
/
"""
_TRIGGER = """create or replace trigger {name}
  before insert on {table}
  for each row
begin
  null;
  :new.ten := {call}(1);
end;
/
"""


def temporary_name() -> str:
    return "SSQL_THU_" + "".join(secrets.choice("ABCDEFGHKLMNPQRSTUVXYZ") for _ in range(6))


def cleanup(name: str) -> list[str]:
    """Các lệnh xóa những gì ``write_checks`` tạo ra."""
    return [f"drop trigger {name}_G", f"drop package {name}_P", f"drop table {name}_T purge"]


def _compile(connection: Connection, text: str) -> list[CompileError]:
    """Biên dịch như trong Program Window."""
    found = []
    for statement in splitter.split(text):
        header = splitter.parse_unit(statement.text)
        warned = execute(connection, statement.text, DDL).compiled_with_errors
        rows = dictionary.compile_errors(connection, connection.username, header.name, header.type)
        expect(warned, bool(rows), "cảnh báo của driver khi biên dịch có lỗi")
        found += errors.map_compile_errors(statement.text, *line_col(text, statement.start), rows)
    return found


def write_checks(name: str) -> list[Check]:
    table, package, trigger = f"{name}_T", f"{name}_P", f"{name}_G"
    made = []

    def rows(connection: Connection) -> list[tuple]:
        return [tuple(row) for row in _query(connection, f"select id, ten from {table} order by id").rows]

    def insert(connection: Connection, number: int) -> None:
        result = execute(connection, f"insert into {table} (id, ten) values (:b_id, :b_ten)", DML, binds=[
            Bind("b_id", "NUMBER", str(number)), Bind("b_ten", "VARCHAR2", WORDS)])
        expect(result.rowcount, 1, "số dòng thêm")
        expect(connection.in_transaction(), True, "có thay đổi chưa commit")

    def create(connection: Connection) -> None:
        execute(connection, f"create table {table} (id number not null, ten varchar2(200 char))", DDL)
        made.append(table)

    def change(connection: Connection) -> None:
        insert(connection, 1)
        connection.rollback()
        expect(rows(connection), [], "bảng sau rollback")
        insert(connection, 1)
        connection.commit()
        expect(connection.in_transaction(), False, "có thay đổi chưa commit, sau khi commit")
        expect(rows(connection), [(Decimal(1), WORDS)], "bảng sau commit")

    def plan(connection: Connection) -> None:
        sql = f"select * from {table} where id = :x"
        for pending in (False, True):       # đang có thay đổi chưa commit thì Explain Plan không được làm mất nó
            if pending:
                insert(connection, 2)
            steps, text = executor.explain(connection, sql)
            if not steps or not steps[0].operation.startswith("SELECT STATEMENT") or table not in text:
                raise Wrong(f"kế hoạch không có tên bảng: {_short(text)}")
            expect(connection.in_transaction(), pending, "có thay đổi chưa commit, sau Explain Plan")
        expect(len(rows(connection)), 2, "số dòng sau Explain Plan")
        connection.rollback()

    def marks(connection: Connection, text: str) -> None:
        found = [(item.line + 1, item.column + 1) for item in _compile(connection, text)]
        line, column = line_col(text, text.index(_MISSING))
        expect(found, [(line + 1, column + 1)], "(dòng, cột) của lỗi")

    def bad_package(connection: Connection) -> None:
        marks(connection, _PACKAGE.format(name=package, call=_MISSING))

    def good_package(connection: Connection) -> None:
        expect(_compile(connection, _PACKAGE.format(name=package, call="2 * ")), [], "lỗi biên dịch")
        result = execute(connection, f"begin :kq := {package}.tinh(21); end;", PLSQL, binds=[Bind("kq", "NUMBER")])
        expect(result.binds["kq"], Decimal(42), "kết quả của hàm")
        expect(dictionary.package_members(connection, connection.username, package), ["TINH"], "các hàm trong package")
        if "return 2 * (p);" not in dictionary.source(connection, connection.username, package, "PACKAGE BODY"):
            raise Wrong("mã nguồn đọc về không giống mã vừa biên dịch")

    def bad_trigger(connection: Connection) -> None:
        marks(connection, _TRIGGER.format(name=trigger, table=table, call=_MISSING))

    def refused(connection: Connection, statements: list[str], *codes: str) -> None:
        """Gửi lệnh quản trị với tên không có thật: Oracle hiểu câu lệnh thì mới tới lượt báo là không có thứ đó."""
        for sql in statements:
            try:
                execute(connection, sql, DDL)
            except DbError as error:
                if error.code not in codes:
                    raise DbError(f"{error}\n{sql}") from None
            else:
                raise Wrong(f"Oracle không báo lỗi với lệnh: {sql}")

    spec = admin.FileSpec(f"{_NOWHERE}/{name}.dbf", 10, True, 1, 20)
    endless = admin.FileSpec(spec.name, 1024)

    def add_files(connection: Connection) -> None:
        refused(connection, [admin.add_file(name, item, temporary) for item in (spec, endless) for temporary in (False, True)], "ORA-00959")

    def change_files(connection: Connection) -> None:
        refused(connection, [sql for temporary in (False, True) for sql in (
            admin.resize_file(spec.name, 20, temporary), admin.change_growth(spec.name, True, 1, 20, temporary),
            admin.change_growth(spec.name, True, 100, None, temporary), admin.change_growth(spec.name, False, temporary=temporary),
        )], "ORA-01516")

    def create_space(connection: Connection) -> None:
        try:
            refused(connection, [admin.create_tablespace(name, spec)], "ORA-01119", "ORA-65250")
        except Wrong:       # không thể có, nhưng nếu tạo được thật thì phải xóa ngay
            execute(connection, f"drop tablespace {name} including contents and datafiles", DDL)
            raise

    def kill(connection: Connection) -> None:
        me = monitor.one(connection, monitor.MYSELF)
        refused(connection, [admin.kill_session(me["sid"], me["serial"] + 1)], "ORA-00030")     # số của chính mình, serial sai: không trúng ai

    def clean(connection: Connection) -> None:
        connection.rollback()
        left = []
        for sql in cleanup(name):
            try:
                execute(connection, sql, DDL)
            except Exception as error:
                problem = str(connection.convert_error(error))
                if errors.error_code(problem) not in ("ORA-00942", "ORA-04043", "ORA-04080"):      # vốn chưa được tạo
                    left.append(f"{sql};  -- {problem.splitlines()[0]}")
        if left:
            raise Wrong("chưa xóa hết, hãy chạy tay:\n" + "\n".join(left))
        expect([item.name for item in dictionary.names_like(connection, connection.username, name)], [], "đối tượng còn sót")

    def after_table(run):
        def guarded(connection: Connection) -> None:
            if not made:
                raise Skip("vì không tạo được bảng")
            run(connection)

        return guarded

    return [
        Check(WRITES, "tạo bảng", create, writes=True),
        Check(WRITES, "insert, rollback, commit", after_table(change), writes=True),
        Check(WRITES, "Explain Plan", after_table(plan), writes=True),
        Check(WRITES, "chỉ chỗ sai khi biên dịch package", bad_package, writes=True),
        Check(WRITES, "biên dịch và chạy package", good_package, writes=True),
        Check(WRITES, "chỉ chỗ sai khi biên dịch trigger", after_table(bad_trigger), writes=True),
        Check(WRITES, "lệnh thêm datafile, tempfile", add_files, writes=True),
        Check(WRITES, "lệnh đổi cỡ, tự tăng cỡ file", change_files, writes=True),
        Check(WRITES, "lệnh tạo tablespace", create_space, writes=True),
        Check(WRITES, "lệnh ngắt phiên", kill, writes=True),
        Check(WRITES, "xóa các đối tượng tạm", clean, writes=True, cleans=True),
    ]
