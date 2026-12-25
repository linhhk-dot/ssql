"""Số liệu giám sát database. Chỉ có SELECT trên các view v$ và dba_, tương thích từ bản 11.2.

Mỗi câu đặt bí danh cho cột; hàm ``select`` trả về mỗi dòng là một dict theo bí danh đó.
Các view cần Diagnostics Pack (ASH, AWR: v$active_session_history, dba_hist_*) không được dùng.
"""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any

from ..core.errors import NOT_ALLOWED, error_code
from .backend import Connection, DbError
from .dictionary import opened

Row = dict[str, Any]


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def select(connection: Connection, sql: str, **binds: Any) -> list[Row]:
    """Chạy SELECT; bind ``x`` được viết là ``:b_x``."""
    with opened(connection) as cursor:
        cursor.arraysize = cursor.prefetchrows = 500
        cursor.execute(sql, {f"b_{name}": value for name, value in binds.items()})
        names = [item[0].lower() for item in cursor.description]
        return [dict(zip(names, map(_plain, row), strict=True)) for row in cursor.fetchall()]


def one(connection: Connection, sql: str, **binds: Any) -> Row:
    """Dòng đầu tiên; {} nếu không có dòng nào."""
    return next(iter(select(connection, sql, **binds)), {})


# BLOCKING_SESSION không chỉ nói về khóa: phiên chạy truy vấn song song thì "bị chặn" bởi chính tiến trình con của nó,
# phiên đang commit thì bởi LGWR, phiên chờ đọc đĩa thì bởi phiên đang đọc cùng block.
_LOCKED = """s.blocking_session is not null and s.event not like 'PX %'
       and s.wait_class not in ('Idle', 'Commit', 'User I/O', 'System I/O', 'Network')"""
_BLOCKER = f"""case when {_LOCKED}
         then s.blocking_session end blocker,
       case when {_LOCKED}
         then nullif(s.blocking_instance, to_number(sys_context('userenv', 'instance'))) end blocker_instance"""

# --- Tổng quan ---------------------------------------------------------------

INSTANCE = """
select i.instance_name, i.host_name, i.startup_time, i.instance_number, i.parallel, sysdate read_at
  from v$instance i"""
DATABASE = """
select d.name db_name, sys_context('userenv', 'db_name') here, d.open_mode, d.log_mode, d.database_role
  from v$database d"""
COUNTERS = """
select s.name, s.value
  from v$sysstat s
 where s.name in ('session logical reads', 'physical read total bytes', 'physical write total bytes',
                  'redo size', 'user commits', 'user rollbacks', 'execute count', 'parse count (hard)',
                  'physical reads cache', 'db block gets from cache', 'consistent gets from cache')"""
HOST = """
select o.stat_name name, o.value
  from v$osstat o
 where o.stat_name in ('NUM_CPUS', 'BUSY_TIME', 'IDLE_TIME')"""
ACTIVE_SESSIONS = """
select case when s.state = 'WAITING' then s.wait_class else 'CPU' end wait_class, count(*) total
  from v$session s
 where s.status = 'ACTIVE' and s.type = 'USER'
   and s.sid <> to_number(sys_context('userenv', 'sid'))
   and (s.state <> 'WAITING' or s.wait_class <> 'Idle')
 group by case when s.state = 'WAITING' then s.wait_class else 'CPU' end"""
SESSION_COUNTS = f"""
select count(*) total,
       sum(case when s.type = 'USER' then 1 else 0 end) users,
       sum(case when s.type = 'USER' and {_LOCKED} then 1 else 0 end) blocked
  from v$session s"""
LIMITS = """
select r.resource_name name, r.current_utilization used, r.max_utilization peak, trim(r.limit_value) most
  from v$resource_limit r
 where r.resource_name in ('processes', 'sessions')"""
SGA = """
select g.name, g.bytes value
  from v$sgainfo g
 where g.name in ('Maximum SGA Size', 'Buffer Cache Size', 'Shared Pool Size')"""
# Trong PDB, V$PGASTAT cho số nhỏ hơn hẳn tổng của các tiến trình (UAT 19.33: 275 MB và 751 MB).
# Cộng từ V$PROCESS thì có cả tiến trình nền, khớp với trang Tiến trình.
PGA = """
select 'allocated' name, sum(p.pga_alloc_mem) value
  from v$process p
union all
select g.name, g.value
  from v$pgastat g
 where g.name = 'aggregate PGA target parameter'"""
PROCESS_COUNT = """
select count(*) total
  from v$process p"""
# Trong PDB, V$RESOURCE_LIMIT và V$RECOVERY_FILE_DEST có thể trống; tham số thì vẫn thấy.
SETTINGS = """
select p.name, p.value
  from v$parameter p
 where p.name in ('processes', 'sessions', 'db_recovery_file_dest')"""
RECOVERY_AREA = """
select f.name, f.space_limit, f.space_used, f.space_reclaimable, f.number_of_files files
  from v$recovery_file_dest f"""
SPACE_WARNING = """
select m.tablespace_name name, m.used_percent used_pct, t.contents
  from dba_tablespace_usage_metrics m
  join dba_tablespaces t on t.tablespace_name = m.tablespace_name
 where t.contents = 'PERMANENT' and m.used_percent >= :b_least
 order by m.used_percent desc"""




def pairs(connection: Connection, sql: str) -> dict[str, Any]:
    """Kết quả của câu có hai cột name, value."""
    return _as_dict(select(connection, sql))


def _as_dict(rows: list[Row]) -> dict[str, Any]:
    return {row["name"]: row["value"] for row in rows}


def overview(connection: Connection, with_space: bool) -> Row:
    """Số liệu cho trang tổng quan. Phần nào user không có quyền xem thì bỏ phần đó, không hỏng cả trang."""
    first = lambda rows: rows[0] if rows else None
    parts = {
        "counters": (COUNTERS, _as_dict), "host": (HOST, _as_dict), "active": (ACTIVE_SESSIONS, list),
        "counts": (SESSION_COUNTS, first), "limits": (LIMITS, list), "sga": (SGA, _as_dict), "pga": (PGA, _as_dict),
        "area": (RECOVERY_AREA, first), "instance": (INSTANCE, first), "database": (DATABASE, first),
    }
    result: Row = {"at": time.time(), "denied": []}
    for name, (sql, shape) in parts.items():
        result[name] = shape(_if_allowed(connection, result["denied"], name, sql))
        if name == "counters":
            result["at"] = time.time()
    if with_space:
        result["space"] = _if_allowed(connection, result["denied"], "space", SPACE_WARNING, least=85)
    if len(result["denied"]) >= len(parts):
        raise DbError("ORA-00942: table or view does not exist")
    if not result["limits"] or not result["area"]:
        _look_at_settings(connection, result)
    return result


def _look_at_settings(connection: Connection, result: Row) -> None:
    """Bù phần mà PDB không cho thấy: số phiên, số tiến trình so với tham số, và vùng khôi phục có bật hay không."""
    settings = _as_dict(_if_allowed(connection, result["denied"], "settings", SETTINGS))
    if not result["area"] and settings.get("db_recovery_file_dest"):
        result["area"] = {"hidden": True}
    if not result["limits"]:
        used = {
            "processes": sum(row["total"] for row in _if_allowed(connection, result["denied"], "process_count", PROCESS_COUNT)),
            "sessions": (result["counts"] or {}).get("total"),
        }
        result["limits"] = [{"name": name, "used": count, "peak": None, "most": settings.get(name)} for name, count in used.items() if count]


def recovery_area(connection: Connection) -> Row:
    """{} khi không dùng, {"hidden": True} khi có dùng nhưng từ PDB không xem được."""
    found = one(connection, RECOVERY_AREA)
    if not found and _as_dict(select(connection, SETTINGS)).get("db_recovery_file_dest"):
        return {"hidden": True}
    return found


def _if_allowed(connection: Connection, denied: list[str], name: str, sql: str, **binds: Any) -> list[Row]:
    try:
        return select(connection, sql, **binds)
    except Exception as error:
        problem = connection.convert_error(error)
        if error_code(str(problem)) not in NOT_ALLOWED:
            raise
        denied.append(name)
        return []


# --- Phiên và tiến trình -----------------------------------------------------

SESSIONS = f"""
select s.sid, s.serial# serial, s.username, s.status, s.type, s.osuser, s.machine, s.program, s.module, s.action,
       s.client_identifier client_id, s.logon_time, s.last_call_et call_seconds, s.sql_id, s.sql_child_number child,
       s.prev_sql_id, s.prev_child_number prev_child, s.event, s.wait_class, s.state, s.seconds_in_wait wait_seconds,
       {_BLOCKER},
       s.server, s.service_name, s.process, p.spid, p.pga_alloc_mem pga,
       i.physical_reads disk_reads, i.block_gets + i.consistent_gets logical_reads
  from v$session s
  left join v$process p on p.addr = s.paddr
  left join v$sess_io i on i.sid = s.sid"""
PROCESSES = """
select p.pid, p.spid, p.pname, p.program, p.background, p.pga_used_mem pga_used, p.pga_alloc_mem pga,
       p.pga_max_mem pga_peak, p.tracefile, s.sid, s.serial# serial, s.username, s.status, s.module, s.event, s.type,
       s.logon_time, s.osuser, s.machine, s.sql_id, s.sql_child_number child, s.prev_sql_id,
       s.prev_child_number prev_child, s.process
  from v$process p
  left join v$session s on s.paddr = p.addr
 where p.spid is not null"""
MYSELF = """
select s.sid, s.serial# serial, s.machine, s.process
  from v$session s
 where s.sid = to_number(sys_context('userenv', 'sid'))"""

SQL_TEXT = """
select t.full_text, t.plan_hash, t.executions, t.elapsed, t.cpu, t.buffer_gets, t.disk_reads, t.rows_processed,
       t.schema_name, t.child
  from (select q.sql_fulltext full_text, q.plan_hash_value plan_hash, q.executions, q.elapsed_time / 1000000 elapsed,
               q.cpu_time / 1000000 cpu, q.buffer_gets, q.disk_reads, q.rows_processed,
               q.parsing_schema_name schema_name, q.child_number child
          from v$sql q
         where q.sql_id = :b_sql_id
         order by case when q.child_number = :b_child then 0 else 1 end, q.last_active_time desc) t
 where rownum = 1"""
CURSOR_PLAN = """
select x.plan_table_output line
  from table(dbms_xplan.display_cursor(:b_sql_id, :b_child, 'TYPICAL')) x"""
SESSION_WAITS = """
select e.event, e.wait_class, e.total_waits waits, e.time_waited_micro / 1000000 seconds,
       e.time_waited_micro / 1000 / nullif(e.total_waits, 0) average_ms, e.max_wait * 10 max_ms
  from v$session_event e
 where e.sid = :b_sid and e.wait_class <> 'Idle'
 order by e.time_waited_micro desc"""
SESSION_LOCKS = """
select l.type lock_type, l.lmode held, l.request wanted, l.ctime seconds, l.block blocking,
       case when l.type = 'TM' then
         (select o.owner || '.' || o.object_name from dba_objects o where o.object_id = l.id1) end object_name
  from v$lock l
 where l.sid = :b_sid
 order by l.request desc, l.lmode desc"""
SESSION_CURSORS = """
select c.sql_id, c.sql_text, c.cursor_type, c.last_sql_active_time active_at
  from v$open_cursor c
 where c.sid = :b_sid"""
SESSION_STATS = """
select n.name, t.value
  from v$sesstat t
  join v$statname n on n.statistic# = t.statistic#
 where t.sid = :b_sid and t.value <> 0
 order by n.name"""


def sql_details(connection: Connection, sql_id: str | None, child: int | None) -> Row | None:
    """Nội dung và số liệu của một câu SQL còn trong shared pool."""
    rows = select(connection, SQL_TEXT, sql_id=sql_id, child=-1 if child is None else child) if sql_id else []
    return rows[0] if rows else None


def cursor_plan(connection: Connection, sql_id: str, child: int | None) -> str:
    if child is None:       # không biết cursor con nào thì lấy cái chạy gần nhất
        found = sql_details(connection, sql_id, None)
        child = found["child"] if found else 0
    return "\n".join(row["line"] or "" for row in select(connection, CURSOR_PLAN, sql_id=sql_id, child=child))


# --- Khóa --------------------------------------------------------------------

BLOCKING = f"""
select s.sid, s.serial# serial, s.username, s.status, s.type, s.osuser, s.machine, s.program, s.module, s.action,
       s.client_identifier client_id, s.event, s.seconds_in_wait wait_seconds, s.last_call_et call_seconds,
       {_BLOCKER},
       s.sql_id, s.sql_child_number child, s.prev_sql_id, s.prev_child_number prev_child, s.process, s.logon_time,
       case when {_LOCKED} then
         (select o.owner || '.' || o.object_name from dba_objects o where o.object_id = s.row_wait_obj#) end wait_object
  from v$session s
 where {_LOCKED}
    or s.sid in (select b.blocking_session
                   from v$session b
                  where {_LOCKED.replace("s.", "b.")}
                    and b.blocking_instance = to_number(sys_context('userenv', 'instance')))"""
LOCKED_OBJECTS = """
select l.session_id sid, s.serial# serial, s.username, s.status, s.type, s.osuser, s.machine, s.program, s.module,
       (select o.owner || '.' || o.object_name from dba_objects o where o.object_id = l.object_id) object_name,
       l.locked_mode held, t.start_date started, s.last_call_et call_seconds,
       s.sql_id, s.sql_child_number child, s.prev_sql_id, s.prev_child_number prev_child, s.process, s.logon_time
  from v$locked_object l
  join v$session s on s.sid = l.session_id
  left join v$transaction t on t.addr = s.taddr"""
LOCK_MODES = {
    0: "", 1: "Null", 2: "Row Share", 3: "Row Exclusive", 4: "Share", 5: "Share Row Exclusive", 6: "Exclusive",
}

# --- SQL tốn tài nguyên ------------------------------------------------------

TOP_SQL_ORDERS = {
    "elapsed": "Tổng thời gian", "per_run": "Thời gian mỗi lần chạy", "cpu": "CPU",
    "buffer_gets": "Đọc logic", "disk_reads": "Đọc đĩa", "executions": "Số lần chạy",
}
TOP_SQL = """
select t.sql_id, t.sql_text, t.executions, t.elapsed, t.per_run, t.cpu, t.io_wait, t.buffer_gets, t.disk_reads,
       t.rows_processed, t.active_at, t.plan_hash,
       (select max(q.parsing_schema_name) from v$sql q where q.sql_id = t.sql_id) schema_name,
       (select max(q.module) from v$sql q where q.sql_id = t.sql_id) module
  from (select r.sql_id, r.sql_text, r.executions, r.elapsed, r.per_run, r.cpu, r.io_wait, r.buffer_gets,
               r.disk_reads, r.rows_processed, r.active_at, r.plan_hash
          from (select a.sql_id, substr(a.sql_text, 1, 300) sql_text, a.executions,
                       a.elapsed_time / 1000000 elapsed, a.elapsed_time / 1000000 / greatest(a.executions, 1) per_run,
                       a.cpu_time / 1000000 cpu, a.user_io_wait_time / 1000000 io_wait, a.buffer_gets, a.disk_reads,
                       a.rows_processed, a.last_active_time active_at, a.plan_hash_value plan_hash
                  from v$sqlstats a
                 where a.last_active_time >= sysdate - :b_minutes / 1440) r
         order by {order} desc) t
 where rownum <= :b_most"""


def top_sql(connection: Connection, order: str, minutes: int, most: int = 50) -> list[Row]:
    if order not in TOP_SQL_ORDERS:
        raise ValueError(order)
    return select(connection, TOP_SQL.format(order=f"r.{order}"), minutes=minutes, most=most)


# --- I/O ---------------------------------------------------------------------

FILE_IO = """
select d.tablespace_name, d.file_name, f.phyrds reads, f.phywrts writes, f.phyblkrd * t.block_size read_bytes,
       f.phyblkwrt * t.block_size write_bytes, f.readtim * 10 read_ms, f.writetim * 10 write_ms
  from v$filestat f
  join dba_data_files d on d.file_id = f.file#
  join dba_tablespaces t on t.tablespace_name = d.tablespace_name
 union all
select d.tablespace_name, d.file_name, f.phyrds, f.phywrts, f.phyblkrd * t.block_size,
       f.phyblkwrt * t.block_size, f.readtim * 10, f.writetim * 10
  from v$tempstat f
  join dba_temp_files d on d.file_id = f.file#
  join dba_tablespaces t on t.tablespace_name = d.tablespace_name"""
FUNCTION_IO = """
select f.function_name name, f.small_read_reqs + f.large_read_reqs reads, f.small_write_reqs + f.large_write_reqs writes,
       (f.small_read_megabytes + f.large_read_megabytes) * 1048576 read_bytes,
       (f.small_write_megabytes + f.large_write_megabytes) * 1048576 write_bytes
  from v$iostat_function f"""
IO_WAITS = """
select e.event name, e.wait_class, e.total_waits waits, e.time_waited_micro / 1000 wait_ms
  from v$system_event e
 where e.wait_class in ('User I/O', 'System I/O', 'Commit')"""


def io_snapshot(connection: Connection) -> dict[str, Any]:
    return {
        "at": time.monotonic(), "files": select(connection, FILE_IO),
        "functions": select(connection, FUNCTION_IO), "waits": select(connection, IO_WAITS),
    }


def rates(new: list[Row], old: list[Row] | None, seconds: float, key: str, fields: tuple[str, ...]) -> list[Row]:
    """Thêm ``<cột>_rate``: tăng bao nhiêu mỗi giây kể từ lần đọc trước. Chưa có gì để so thì để trống."""
    before = {row[key]: row for row in old or []}
    result = []
    for row in new:
        past = before.get(row[key])
        change = {name: row[name] - past[name] for name in fields if past and None not in (row[name], past[name])}
        if seconds <= 0 or any(value < 0 for value in change.values()):     # database vừa khởi động lại
            change = {}
        result.append(row | {f"{name}_rate": change[name] / seconds if name in change else None for name in fields})
    return result


def io_rates(new: list[Row], old: list[Row] | None, seconds: float) -> list[Row]:
    """Như ``rates``, thêm thời gian trung bình (ms) của mỗi lần đọc, ghi hoặc chờ: vừa qua và từ lúc khởi động."""
    timed = {"reads": "read_ms", "writes": "write_ms", "waits": "wait_ms"}
    names = [name for name in ("reads", "writes", "read_bytes", "write_bytes", "waits", *timed.values()) if new and name in new[0]]
    result = rates(new, old, seconds, "file_name" if new and "file_name" in new[0] else "name", tuple(names))
    for row in result:
        for count, waited in timed.items():
            if waited in row:
                row[f"{waited}_now"] = _ratio(row[f"{waited}_rate"], row[f"{count}_rate"])
                row[f"{waited}_all"] = _ratio(row[waited], row[count])
    return result


def _ratio(part: float | None, whole: float | None) -> float | None:
    return part / whole if whole and part is not None else None


# --- Tablespace --------------------------------------------------------------

TABLESPACES = """
select t.tablespace_name name, t.block_size, t.status, t.contents, t.bigfile
  from dba_tablespaces t"""
FILE_TOTALS = """
select f.tablespace_name name, count(*) files, sum(f.bytes) bytes,
       sum(case when f.autoextensible = 'YES' then greatest(f.maxbytes, f.bytes) else f.bytes end) most
  from dba_data_files f
 group by f.tablespace_name
 union all
select f.tablespace_name, count(*), sum(f.bytes),
       sum(case when f.autoextensible = 'YES' then greatest(f.maxbytes, f.bytes) else f.bytes end)
  from dba_temp_files f
 group by f.tablespace_name"""
FREE_TOTALS = """
select f.tablespace_name name, sum(f.bytes) free
  from dba_free_space f
 group by f.tablespace_name"""
TEMP_FREE = """
select f.tablespace_name name, sum(f.free_space) free
  from dba_temp_free_space f
 group by f.tablespace_name"""
DATA_FILES = """
select f.file_id, f.file_name, f.bytes, f.maxbytes, f.autoextensible, f.increment_by, f.status, f.online_status
  from dba_data_files f
 where f.tablespace_name = :b_name
 order by f.file_id"""
TEMP_FILES = """
select f.file_id, f.file_name, f.bytes, f.maxbytes, f.autoextensible, f.increment_by, f.status, f.status online_status
  from dba_temp_files f
 where f.tablespace_name = :b_name
 order by f.file_id"""
FREE_BY_FILE = """
select f.file_id, sum(f.bytes) free
  from dba_free_space f
 where f.tablespace_name = :b_name
 group by f.file_id"""
BIG_SEGMENTS = """
select t.owner, t.segment_name, t.partition_name, t.segment_type, t.bytes, t.extents
  from (select s.owner, s.segment_name, s.partition_name, s.segment_type, s.bytes, s.extents
          from dba_segments s
         where s.tablespace_name = :b_name
         order by s.bytes desc) t
 where rownum <= 50"""
FILE_SETTINGS = """
select p.name, p.value
  from v$system_parameter p
 where p.name in ('db_create_file_dest', 'db_files', 'db_block_size')"""
FILE_COUNT = """
select count(*) total
  from dba_data_files f"""
DISK_GROUPS = """
select g.name, g.total_mb, g.free_mb, g.usable_file_mb
  from v$asm_diskgroup_stat g"""
PRIVILEGES = """
select p.privilege name
  from session_privs p
 where p.privilege in ('ALTER SYSTEM', 'ALTER TABLESPACE', 'ALTER DATABASE', 'CREATE TABLESPACE')"""


def tablespaces(connection: Connection) -> list[Row]:
    totals = {row["name"]: row for row in select(connection, FILE_TOTALS)}
    free = {row["name"]: row["free"] for row in select(connection, FREE_TOTALS)}
    free |= {row["name"]: row["free"] for row in select(connection, TEMP_FREE)}
    result = []
    for row in select(connection, TABLESPACES):
        row["calm"] = row["contents"] != "PERMANENT"     # undo và temp gần đầy là chuyện thường
        total = totals.get(row["name"])
        if not total or total["bytes"] is None:     # đang offline thì Oracle không cho biết cỡ file
            result.append(row | {"files": total["files"] if total else 0, "bytes": None, "used": None, "free": None, "most": None,
                                 "used_pct": None, "most_pct": None})
            continue
        left = free.get(row["name"]) or 0
        used = max(0, total["bytes"] - left)
        result.append(row | {
            "files": total["files"], "bytes": total["bytes"], "used": used, "free": left, "most": total["most"],
            "used_pct": _percent(used, total["bytes"]), "most_pct": _percent(used, total["most"]),
        })
    return result


def _percent(part: float, whole: float | None) -> float | None:
    return 100 * part / whole if whole else None


def disk_groups(connection: Connection) -> list[Row]:
    """Các nhóm đĩa ASM; rỗng nếu database không dùng ASM hoặc user không được xem."""
    return _if_allowed(connection, [], "groups", DISK_GROUPS)


def tablespace_files(connection: Connection, name: str, temporary: bool) -> list[Row]:
    files = select(connection, TEMP_FILES if temporary else DATA_FILES, name=name)
    free = {} if temporary else {row["file_id"]: row["free"] for row in select(connection, FREE_BY_FILE, name=name)}
    for row in files:
        row["free"] = None if temporary else free.get(row["file_id"], 0)
        row["used"] = None if temporary or row["bytes"] is None else row["bytes"] - row["free"]
        row["used_pct"] = None if row["used"] is None else _percent(row["used"], row["bytes"])
        row["grows"] = "Có" if row["autoextensible"] == "YES" else "Không"
        # Không tự tăng thì MAXBYTES là 0, còn cỡ tối đa thật là cỡ hiện tại, như ở dòng tablespace.
        row["most"] = max(row["maxbytes"] or 0, row["bytes"] or 0) or None
    return files


# --- Undo, temp --------------------------------------------------------------

UNDO_SESSIONS = """
select s.sid, s.serial# serial, s.username, s.status, s.type, s.osuser, s.machine, s.program, s.module,
       t.start_date started,
       t.used_ublk * (select to_number(p.value) from v$system_parameter p where p.name = 'db_block_size') bytes,
       t.used_urec records, s.last_call_et call_seconds, s.sql_id, s.sql_child_number child, s.prev_sql_id,
       s.prev_child_number prev_child, s.process, s.logon_time
  from v$transaction t
  join v$session s on s.saddr = t.ses_addr"""
UNDO_EXTENTS = """
select e.tablespace_name, e.status, sum(e.bytes) bytes, count(*) extents
  from dba_undo_extents e
 group by e.tablespace_name, e.status"""
UNDO_HISTORY = """
select max(u.maxquerylen) longest, min(u.tuned_undoretention) retention, sum(u.ssolderrcnt) too_old,
       sum(u.nospaceerrcnt) no_space
  from v$undostat u
 where u.begin_time >= sysdate - 1"""
TEMP_SESSIONS = """
select s.sid, s.serial# serial, s.username, s.status, s.type, s.osuser, s.machine, s.program, s.module,
       u.tablespace tablespace_name, u.segtype kind, u.blocks * t.block_size bytes, s.last_call_et call_seconds,
       s.sql_id, s.sql_child_number child, s.prev_sql_id, s.prev_child_number prev_child, s.process, s.logon_time
  from v$tempseg_usage u
  join v$session s on s.saddr = u.session_addr
  join dba_tablespaces t on t.tablespace_name = u.tablespace"""

# --- Redo, archive -----------------------------------------------------------

REDO_GROUPS = """
select l.group# group_no, l.thread# thread_no, l.sequence# sequence_no, l.bytes, l.archived, l.status, l.first_time,
       f.member
  from v$log l
  join v$logfile f on f.group# = l.group#
 order by l.thread#, l.group#, f.member"""
LOG_SWITCHES = """
select trunc(h.first_time, 'HH24') at_hour, count(*) total
  from v$log_history h
 where h.first_time >= trunc(sysdate) - :b_days
 group by trunc(h.first_time, 'HH24')"""
RECOVERY_USAGE = """
select u.file_type, u.percent_space_used used_pct, u.percent_space_reclaimable reclaimable_pct, u.number_of_files files
  from v$recovery_area_usage u
 where u.number_of_files > 0"""

# --- Tác vụ dài, tham số, alert log ------------------------------------------

LONG_OPERATIONS = """
select l.sid, l.serial# serial, l.username, l.opname, l.target, l.sofar, l.totalwork, l.units, l.start_time,
       l.last_update_time, l.time_remaining, l.elapsed_seconds, l.message, l.sql_id,
       100 * l.sofar / l.totalwork done_pct
  from v$session_longops l
 where l.totalwork > 0 and (l.sofar < l.totalwork or l.last_update_time >= sysdate - 1 / 24)"""
PARAMETERS = """
select p.name, p.display_value value, p.isdefault, p.ismodified, p.issys_modifiable, p.isdeprecated, p.description
  from v$system_parameter p
 order by p.name"""
ALERT_LOG = """
select t.at_time, t.message_type, t.message
  from (select cast(a.originating_timestamp as date) at_time, a.message_type, a.message_text message
          from v$diag_alert_ext a
         where a.originating_timestamp >= systimestamp - numtodsinterval(:b_hours, 'HOUR')
         order by a.originating_timestamp desc) t
 where rownum <= 3000"""
