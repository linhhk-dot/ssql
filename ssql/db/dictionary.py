"""Đọc từ điển dữ liệu của Oracle. Chỉ có SELECT, tương thích từ bản 11.2."""

from __future__ import annotations

import re
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any, Iterator

from ..core.errors import NOT_ALLOWED, error_code
from ..core.testblock import Argument
from .backend import Connection

OBJECT_TYPES = (
    "TABLE", "VIEW", "MATERIALIZED VIEW", "PACKAGE", "PROCEDURE", "FUNCTION", "TRIGGER",
    "TYPE", "SEQUENCE", "SYNONYM", "INDEX", "DATABASE LINK", "QUEUE", "JOB", "JAVA SOURCE", "JAVA CLASS", "JAVA RESOURCE",
)
PAGE = 5000     # số tên mỗi lượt: ít lượt đi về khi mạng chậm, mà thêm vào cây vẫn không khựng
SOURCE_TYPES = {
    "PACKAGE", "PACKAGE BODY", "PROCEDURE", "FUNCTION", "TRIGGER", "TYPE", "TYPE BODY",
}
WITHOUT_DDL = {"JAVA CLASS", "JAVA RESOURCE"}       # database chỉ giữ bản đã nạp, không dựng lại được câu CREATE
DETAILS = {"DATABASE LINK": "link_details", "QUEUE": "queue_details", "JOB": "job_details"}     # loại -> tên hàm đọc chi tiết


@dataclass(frozen=True)
class DbObject:
    owner: str
    name: str
    type: str
    valid: bool = True


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool = True
    comment: str = ""


@contextmanager
def opened(connection: Connection) -> Iterator[Any]:
    """Con trỏ tự đóng. Khi mất mạng thì đóng cũng lỗi, không để lỗi đó che mất lỗi thật."""
    cursor = connection.cursor()
    try:
        yield cursor
    except BaseException:
        with suppress(Exception):
            cursor.close()
        raise
    cursor.close()


def _rows(connection: Connection, sql: str, **binds: Any) -> list[tuple]:
    """Chạy SELECT. Bind ``x`` được viết là ``:b_x`` để không trùng từ khóa của Oracle."""
    with opened(connection) as cursor:
        cursor.arraysize = cursor.prefetchrows = 500
        cursor.execute(sql, {f"b_{name}": value for name, value in binds.items()})
        return cursor.fetchall()


def _refused(error: Exception) -> bool:
    """User này không được dùng một thứ trong câu lệnh. ORA-00904 là khi thứ đó là một hàm, như DBMS_JAVA."""
    return error_code(str(error)) in NOT_ALLOWED | {"ORA-00904"}


def _views(connection: Connection, owner: str) -> list[tuple[str, str]]:
    """(tiền tố của view, cột chủ sở hữu) để đọc đồ của một schema, thử lần lượt.

    View DBA_… thấy đủ mọi schema, và trên EBS còn nhanh hơn nhiều. Không được xem thì đồ của chính mình đọc ở USER_…,
    vốn không có cột OWNER nên so với hàm USER; đồ của schema khác thì ở ALL_….
    """
    return [("dba", "owner"), ("user", "user") if owner == connection.username else ("all", "owner")]


def _widest(connection: Connection, sql: str, owner: str, **binds: Any) -> list[tuple]:
    """Chạy ``sql`` trên view rộng nhất mà user này được xem. {0} và {1} trong câu là hai phần mà _views() trả về."""
    widest, other = (sql.format(*view) for view in _views(connection, owner))
    try:
        return _rows(connection, widest, owner=owner, **binds)
    except Exception as error:
        if not _refused(error):
            raise
    return _rows(connection, other, owner=owner, **binds)


def whereabouts(connection: Connection) -> tuple[str, str]:
    """(tên database, tên máy chủ) mà phiên này đang đứng."""
    names = "sys_context('userenv', 'db_name'), sys_context('userenv', 'server_host')"
    return _rows(connection, f"select {names} from dual")[0]


def schemas(connection: Connection) -> list[str]:
    """Mọi schema, cộng PUBLIC: không phải user nhưng là chủ của synonym và database link dùng chung."""
    return sorted(["PUBLIC", *(row[0] for row in _rows(connection, "select username from all_users"))])


def like_pattern(text: str) -> str:
    """Người dùng gõ % thì dùng nguyên; không thì tìm tên có chứa đoạn đó."""
    text = text.strip().upper()
    if not text:
        return "%"
    return text if "%" in text else f"%{text}%"


# Package hay type mà body hỏng thì cả đối tượng coi như hỏng: 'INVALID' < 'VALID'.
_USUAL = (
    "select object_name, min(status) from all_objects"
    " where owner = :b_owner and object_type in (:b_type, :b_type || ' BODY') and upper(object_name) like :b_pattern"
    " and object_name not like 'BIN$%' and subobject_name is null group by object_name order by object_name"
)
# ALL_OBJECTS không có database link; queue của schema khác thì nó giấu cả với DBA.
_ELSEWHERE = {
    "DATABASE LINK": "select db_link, 'VALID' from {0}_db_links where {1} = :b_owner and upper(db_link) like :b_pattern order by db_link",
    "QUEUE": "select name, 'VALID' from {0}_queues where {1} = :b_owner and upper(name) like :b_pattern order by name",
}
# Tên Java dài thì từ điển chỉ ghi dạng rút gọn như /1f8a9c0b_Report, DBMS_JAVA mới cho lại tên đầy đủ.
_JAVA = (
    "select name, min(status) from (select {} name, status from all_objects where owner = :b_owner and object_type = :b_type)"
    " where upper(name) like :b_pattern group by name order by name"
)
_FULL_NAME = "case when object_name like '/%' then dbms_java.longname(object_name) else object_name end"


def _lists(connection: Connection, owner: str, object_type: str) -> list[str]:
    """Các câu để liệt kê một loại đối tượng, thử lần lượt tới câu mà user này được phép chạy."""
    if object_type in _ELSEWHERE:
        return [_ELSEWHERE[object_type].format(*view) for view in _views(connection, owner)]
    if object_type.startswith("JAVA"):
        return [_JAVA.format(name) for name in (_FULL_NAME, "object_name")]
    return [_USUAL]


def list_objects(connection: Connection, owner: str, object_type: str, text: str = "") -> Iterator[list[DbObject]]:
    """Mọi đối tượng, xếp theo tên, trả từng trang vì schema APPS của EBS có hàng chục nghìn tên.

    Trang ngắn hơn PAGE là trang cuối, lúc đó con trỏ đã đóng. Bỏ dở giữa chừng thì gọi close().
    """
    binds = {"b_owner": owner, "b_type": object_type, "b_pattern": like_pattern(text)}
    with opened(connection) as cursor:
        cursor.arraysize = cursor.prefetchrows = PAGE
        for sql in (choices := _lists(connection, owner, object_type)):
            try:
                cursor.execute(sql, {name: value for name, value in binds.items() if f":{name}" in sql})
                break
            except Exception as error:
                if sql is choices[-1] or not _refused(error):
                    raise
        found = lambda rows: [DbObject(owner, name, object_type, status != "INVALID") for name, status in rows]
        while len(rows := cursor.fetchmany(PAGE)) == PAGE:
            yield found(rows)
    yield found(rows)


def format_type(name: str, length, precision, scale, char_length, char_used) -> str:
    if name in ("NUMBER", "FLOAT"):
        if precision is None:
            return "INTEGER" if name == "NUMBER" and scale == 0 else name
        return f"{name}({int(precision)},{int(scale)})" if scale else f"{name}({int(precision)})"
    if name in ("VARCHAR2", "CHAR", "NVARCHAR2", "NCHAR"):
        size = int(char_length or length or 0)
        return f"{name}({size} CHAR)" if char_used == "C" and name[0] != "N" else f"{name}({size})"
    if name == "RAW":
        return f"RAW({int(length or 0)})"
    return name


def columns(connection, owner: str, name: str) -> list[Column]:
    rows = _rows(
        connection,
        "select c.column_name, c.data_type, c.data_length, c.data_precision, c.data_scale,"
        " c.char_length, c.char_used, c.nullable, m.comments"
        " from all_tab_columns c left join all_col_comments m"
        " on m.owner = c.owner and m.table_name = c.table_name and m.column_name = c.column_name"
        " where c.owner = :b_owner and c.table_name = :b_name order by c.column_id",
        owner=owner, name=name,
    )
    return [Column(row[0], format_type(*row[1:7]), row[7] == "Y", row[8] or "") for row in rows]


def indexes(connection, owner: str, name: str) -> list[tuple[str, str]]:
    """[(tên index, 'UNIQUE (A, B)')]"""
    rows = _rows(
        connection,
        "select i.owner || '.' || i.index_name, i.uniqueness, c.column_name"
        " from all_indexes i join all_ind_columns c"
        " on c.index_owner = i.owner and c.index_name = i.index_name"
        " where i.table_owner = :b_owner and i.table_name = :b_name"
        " order by i.index_name, c.column_position",
        owner=owner, name=name,
    )
    return _group(rows, lambda kind: "UNIQUE " if kind == "UNIQUE" else "")


def constraints(connection, owner: str, name: str) -> list[tuple[str, str]]:
    rows = _rows(
        connection,
        "select c.constraint_name, c.constraint_type, cc.column_name"
        " from all_constraints c join all_cons_columns cc"
        " on cc.owner = c.owner and cc.constraint_name = c.constraint_name"
        " where c.owner = :b_owner and c.table_name = :b_name and c.constraint_type in ('P', 'U', 'R')"
        " order by decode(c.constraint_type, 'P', 1, 'U', 2, 3), c.constraint_name, cc.position",
        owner=owner, name=name,
    )
    label = {"P": "PRIMARY KEY ", "U": "UNIQUE ", "R": "FOREIGN KEY "}
    return _group(rows, lambda kind: label.get(kind, ""))


def _group(rows, label) -> list[tuple[str, str]]:
    grouped: dict[str, tuple[str, list[str]]] = {}
    for name, kind, column in rows:
        grouped.setdefault(name, (kind, []))[1].append(column)
    return [(name, f"{label(kind)}({', '.join(items)})") for name, (kind, items) in grouped.items()]


def triggers(connection, owner: str, name: str) -> list[DbObject]:
    rows = _rows(
        connection,
        "select owner, trigger_name, status from all_triggers"
        " where table_owner = :b_owner and table_name = :b_name order by trigger_name",
        owner=owner, name=name,
    )
    return [DbObject(trigger_owner, trigger, "TRIGGER") for trigger_owner, trigger, _ in rows]


def package_members(connection, owner: str, name: str) -> list[str]:
    rows = _rows(
        connection,
        "select procedure_name, min(subprogram_id) from all_procedures"
        " where owner = :b_owner and object_name = :b_name and procedure_name is not null"
        " group by procedure_name order by procedure_name",
        owner=owner, name=name,
    )
    return [row[0] for row in rows]


def resolve(connection, owner: str, name: str, *, _depth: int = 0) -> DbObject | None:
    """Tìm đối tượng theo tên, đi xuyên qua synonym (cả PUBLIC)."""
    rows = _rows(
        connection,
        "select owner, object_name, object_type, status from all_objects"
        " where object_name = :b_name and owner in (:b_owner, 'PUBLIC') and subobject_name is null"
        " and object_type in ('TABLE', 'VIEW', 'MATERIALIZED VIEW', 'PACKAGE', 'PROCEDURE',"
        " 'FUNCTION', 'TYPE', 'SYNONYM', 'SEQUENCE', 'TRIGGER')"
        " order by decode(owner, 'PUBLIC', 2, 1), decode(object_type, 'SYNONYM', 2, 1), object_type",
        name=name, owner=owner,
    )
    if not rows:
        return None
    found = DbObject(rows[0][0], rows[0][1], rows[0][2], rows[0][3] != "INVALID")
    if found.type != "SYNONYM" or _depth >= 5:
        return found
    target = _synonym_target(connection, found)
    if not target or not target[0][0]:
        return found
    return resolve(connection, target[0][0], target[0][1], _depth=_depth + 1) or found


def _synonym_target(connection, synonym: DbObject) -> list[tuple]:
    return _widest(     # ALL_SYNONYMS mất khoảng 2 giây trên EBS, DBA_SYNONYMS thì 0,1 giây
        connection, "select table_owner, table_name from {0}_synonyms where {1} = :b_owner and synonym_name = :b_name and db_link is null",
        owner=synonym.owner, name=synonym.name,
    )


def _facts(labels: tuple[str, ...], rows: list[tuple]) -> list[tuple[str, str]]:
    """Dòng đầu tiên thành các cặp (nhãn, giá trị), bỏ mục trống. Không có dòng nào: đối tượng vừa bị xóa."""
    if not rows:
        return []
    values = [" ".join(str(value or "").split()) for value in rows[0]]
    return [(label, value) for label, value in zip(labels, values, strict=True) if value]


def link_details(connection, owner: str, name: str) -> list[tuple[str, str]]:
    rows = _widest(
        connection, "select username, host, to_char(created, 'DD/MM/YYYY HH24:MI') from {0}_db_links where {1} = :b_owner and db_link = :b_name",
        owner=owner, name=name,
    )
    return _facts(("User", "Nơi đến", "Tạo lúc"), [(user or "user đang đăng nhập", *rest) for user, *rest in rows])


def queue_details(connection, owner: str, name: str) -> list[tuple[str, str]]:
    return _facts(("Bảng", "Loại", "Cho gửi vào", "Cho lấy ra", "Số lần thử lại", "Ghi chú"), _widest(
        connection, "select queue_table, queue_type, enqueue_enabled, dequeue_enabled, to_char(max_retries), user_comment"
        " from {0}_queues where {1} = :b_owner and name = :b_name", owner=owner, name=name,
    ))


def job_details(connection, owner: str, name: str) -> list[tuple[str, str]]:
    return _facts(("Trạng thái", "Việc", "Lịch", "Chạy gần nhất", "Chạy lần tới", "Số lần chạy", "Số lần lỗi", "Ghi chú"), _widest(
        connection, "select state, nvl(job_action, program_owner || '.' || program_name),"
        " nvl(repeat_interval, nvl2(schedule_name, schedule_owner || '.' || schedule_name, null)),"
        " to_char(last_start_date, 'DD/MM/YYYY HH24:MI:SS'), to_char(next_run_date, 'DD/MM/YYYY HH24:MI:SS'),"
        " to_char(run_count), to_char(failure_count), comments"
        " from {0}_scheduler_jobs where {1} = :b_owner and job_name = :b_name and job_subname is null", owner=owner, name=name,
    ))


def source(connection, owner: str, name: str, object_type: str) -> str:
    """Mã nguồn đúng như trong ALL_SOURCE (không có CREATE OR REPLACE)."""
    rows = _rows(
        connection,
        "select text from all_source where owner = :b_owner and name = :b_name and type = :b_type order by line",
        owner=owner, name=name, type=object_type,
    )
    return "".join(row[0] or "\n" for row in rows).replace("\r\n", "\n")


def is_wrapped(text: str) -> bool:
    return " wrapped" in text.split("\n", 1)[0].lower()


def compile_errors(connection, owner: str, name: str, object_type: str) -> list[tuple]:
    return _rows(
        connection,
        "select line, position, text, attribute from all_errors"
        " where owner = :b_owner and name = :b_name and type = :b_type order by sequence",
        owner=owner, name=name, type=object_type,
    )


NO_DDL = "ORA-31603"        # DBMS_METADATA không thấy đối tượng, dù từ điển có
_METADATA_NAMES = {"DATABASE LINK": "DB_LINK", "QUEUE": "AQ_QUEUE", "JOB": "PROCOBJ"}       # loại mà DBMS_METADATA gọi khác tên


def ddl(connection, owner: str, name: str, object_type: str) -> str:
    try:
        rows = _rows(
            connection,
            "select dbms_metadata.get_ddl(:b_type, :b_name, :b_owner) from dual",
            type=_METADATA_NAMES.get(object_type, object_type.replace(" ", "_")), name=name, owner=owner,
        )
    except Exception as error:
        if object_type == "VIEW" and NO_DDL in str(error) and (text := view_ddl(connection, owner, name)):
            return text
        raise
    text = rows[0][0]
    text = (text.read() if hasattr(text, "read") else text or "").strip()
    if object_type == "QUEUE":      # DBMS_METADATA viết "... ) END", thiếu cả hai dấu chấm phẩy
        text = re.sub(r"\)\s*END$", ");\nEND;", text)
    return text


def view_ddl(connection, owner: str, name: str) -> str:
    """Câu CREATE VIEW ghép từ ALL_VIEWS, cho view mà DBMS_METADATA từ chối: view nội bộ của Oracle, hoặc view
    của schema khác khi user không có SELECT_CATALOG_ROLE. Rỗng nếu ALL_VIEWS cũng không cho xem: trong PDB, mã của
    view hệ thống nằm ở root.
    """
    rows = _rows(
        connection,
        "select text from all_views where owner = :b_owner and view_name = :b_name and view_type is null",
        owner=owner, name=name,
    )
    if not rows or not rows[0][0]:
        return ""
    names = ", ".join(f'"{column.name}"' for column in columns(connection, owner, name))
    return (f"-- Ghép từ ALL_VIEWS, vì DBMS_METADATA không cho lấy câu lệnh của view này\n"
            f'CREATE OR REPLACE FORCE VIEW "{owner}"."{name}"{f" ({names})" if names else ""} AS\n{rows[0][0].strip()}')


def arguments(connection, owner: str, package: str | None, name: str) -> list[Argument]:
    """Tham số của thủ tục/hàm. Với hàm nạp chồng, lấy phiên bản đầu tiên.

    Phải tìm theo số của đối tượng: lọc ALL_ARGUMENTS theo tên thì Oracle đọc tham số của cả schema, với EBS là hơn một phút.
    Số lấy từ ALL_PROCEDURES chứ không phải ALL_OBJECTS: trong PDB, package của Oracle có số ở root khác số ở PDB.
    ALL_ARGUMENTS dùng số ở root, còn ALL_PROCEDURES thì có khi cho cả hai (SYS.DBMS_STATS), nên phải thử từng số.
    """
    numbers = _rows(
        connection,
        "select distinct object_id from all_procedures where owner = :b_owner and object_name = :b_name"
        " and object_type in ('PACKAGE', 'TYPE', 'PROCEDURE', 'FUNCTION')",
        owner=owner, name=package or name,
    )
    rows: list[tuple] = []
    for number, in numbers:
        rows = _rows(
            connection,
            "select argument_name, data_type, in_out, type_owner, type_name, type_subname, defaulted, overload"
            " from all_arguments where object_id = :b_id and object_name = :b_name and data_level = 0"
            " order by to_number(overload) nulls first, position, sequence",
            id=number, name=name,
        )
        if rows:
            break
    result = []
    for argument, data_type, direction, type_owner, type_name, subname, defaulted, overload in rows:
        if overload != rows[0][7]:
            break
        if not data_type:
            continue    # thủ tục không có tham số vẫn có một dòng trống
        full_type = ".".join(filter(None, (type_owner, type_name, subname)))
        result.append(Argument(argument, data_type, direction or "IN", full_type, defaulted == "Y"))
    return result


def names_like(connection, owner: str, prefix: str, limit: int = 60) -> list[DbObject]:
    rows = _rows(
        connection,
        "select object_name, object_type from (select distinct object_name, object_type from all_objects"
        " where owner = :b_owner and object_name like :b_pattern escape '\\' and subobject_name is null"
        " and object_type in ('TABLE', 'VIEW', 'SYNONYM', 'PACKAGE', 'PROCEDURE', 'FUNCTION',"
        " 'SEQUENCE', 'TYPE', 'MATERIALIZED VIEW') order by object_name) where rownum <= :b_limit",
        owner=owner, limit=limit,
        pattern=prefix.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%") + "%",
    )
    return [DbObject(owner, name, kind) for name, kind in rows]
