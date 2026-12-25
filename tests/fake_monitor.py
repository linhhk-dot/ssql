"""Số liệu giám sát giả: một database EBS cỡ vừa đang có người làm việc.

``answer`` nhận đúng câu SQL trong ssql/db/monitor.py và trả về đúng những cột câu đó hỏi,
thiếu cột nào thì báo lỗi ngay, nên đổi câu truy vấn mà quên sửa ở đây là test sẽ đỏ.
"""

from __future__ import annotations

import datetime as dt
import math
import re
import time

from ssql.db import monitor
from ssql.db.backend import DbError

GB = 1024**3
MB = 1024**2
NOW = dt.datetime(2026, 12, 25, 9, 40, 12)
_QUERIES = {value: name for name, value in vars(monitor).items() if isinstance(value, str) and value.startswith("\nselect")}
SQL = {
    "7ws837zynp1zv": "select hdr.header_id, hdr.order_number, hdr.ordered_date\n  from oe_order_headers_all hdr\n where hdr.org_id = :1\n   and hdr.flow_status_code = 'BOOKED'\n order by hdr.ordered_date desc",
    "9babjv8yq8ru3": "BEGIN fnd_concurrent.set_completion_status(:1, :2); END;",
    "d2m5k7xw1r4pa": "update mtl_onhand_quantities_detail\n   set transaction_quantity = transaction_quantity - :1\n where inventory_item_id = :2",
    "a8tq0cz3gfu5n": "select sum(xal.accounted_dr) - sum(xal.accounted_cr)\n  from xla_ae_lines xal, xla_ae_headers xah\n where xah.ae_header_id = xal.ae_header_id\n   and xah.period_name = :b1",
    "4rn8vjw2kc9xd": "insert into gl_je_lines (je_header_id, je_line_num, code_combination_id) values (:1, :2, :3)",
}


def aliases(sql: str) -> list[str]:
    """Tên các cột của câu select ngoài cùng."""
    text = re.sub(r"'[^']*'", "''", sql.lower())
    while "(" in text:
        text = re.sub(r"\([^()]*\)", " ", text)
    columns = re.split(r"\sfrom\s", text)[0].replace("select", "", 1).split(",")
    return [column.split()[-1].rpartition(".")[2] for column in columns]


class FakeMonitor:
    def __init__(self) -> None:
        self.denied: set[str] = set()       # view mà user không được xem
        self.privileges = ["ALTER SYSTEM", "ALTER TABLESPACE", "ALTER DATABASE", "CREATE TABLESPACE"]
        self.commands: list[str] = []       # các lệnh quản trị đã chạy
        self.command_error: Exception | None = None
        self.clock: float | None = None     # None là theo đồng hồ thật
        self._started = time.monotonic()
        self.parameters = {
            "db_create_file_dest": None, "db_files": "200", "db_block_size": "8192", "processes": "800", "open_cursors": "600",
        }
        self.groups: list[dict] = []
        self.recovery = {"name": "/u02/fra", "space_limit": 400 * GB, "space_used": 212 * GB, "space_reclaimable": 40 * GB, "files": 318}
        self.instance = {"instance_name": "UAT", "host_name": "ebs-uat-db", "startup_time": NOW - dt.timedelta(days=12, hours=3),
                         "instance_number": 1, "parallel": "NO", "read_at": NOW}
        self.settings = {"processes": "800", "sessions": "1226", "db_recovery_file_dest": "/u03/fra"}
        self.database = {"db_name": "UAT", "here": "UAT", "open_mode": "READ WRITE", "log_mode": "ARCHIVELOG", "database_role": "PRIMARY"}
        self.sessions = _sessions()
        self.spaces = list(_SPACES)
        self.files = _files()

    # Trả lời

    def answer(self, sql: str, binds: dict) -> tuple[list[tuple], list[str]] | None:
        name = _QUERIES.get(sql) or ("TOP_SQL" if "from v$sqlstats" in sql else None)
        if name is None:
            return None
        if any(re.search(rf"{re.escape(view)}\b", sql) for view in self.denied):
            raise DbError("ORA-00942: table or view does not exist")
        columns = aliases(sql)
        rows = getattr(self, f"_{name.lower()}")(binds)
        return [tuple(row[column] for column in columns) for row in rows], columns

    def run(self, sql: str) -> None:
        """Lệnh quản trị."""
        self.commands.append(sql)
        if self.command_error:
            raise self.command_error
        flat = " ".join(sql.split())
        if match := re.match(r"alter tablespace (\S+) add (?:data|temp)file '([^']+)' size (\d+)([MG])", flat):
            space, path, size, unit = match.groups()
            self.files.append(_file(space, path, int(size) * (GB if unit == "G" else MB), 0, len(self.files) + 1))
        elif match := re.match(r"create tablespace (\S+) datafile '([^']+)' size (\d+)([MG])", flat):
            self.spaces.append((match[1], "PERMANENT", "NO"))
            self.files.append(_file(match[1], match[2], int(match[3]) * (GB if match[4] == "G" else MB), MB, len(self.files) + 1))
        elif match := re.match(r"alter database (?:data|temp)file '([^']+)' resize (\d+)([MG])", flat):
            next(f for f in self.files if f["file_name"] == match[1])["bytes"] = int(match[2]) * (GB if match[3] == "G" else MB)
        elif match := re.match(r"alter system kill session '(\d+),(\d+)' immediate", flat):
            self.sessions = [s for s in self.sessions if (s["sid"], s["serial"]) != (int(match[1]), int(match[2]))]

    def _time(self) -> float:
        return time.monotonic() - self._started if self.clock is None else self.clock

    # Tổng quan

    def _instance(self, _):
        return [self.instance]

    def _database(self, _):
        return [self.database]

    def _counters(self, _):
        t = self._time()
        wave = lambda rate, period, share=.45: rate * (t + share * period / 6.283 * (1 - math.cos(6.283 * t / period)))
        values = {
            "session logical reads": wave(410_000, 170), "physical read total bytes": wave(38 * MB, 140, .7),
            "physical write total bytes": wave(9 * MB, 90, .6), "redo size": wave(2.4 * MB, 110, .6), "user commits": wave(42, 75, .5),
            "user rollbacks": wave(.6, 75), "execute count": wave(2900, 130), "parse count (hard)": wave(3, 60),
            "physical reads cache": wave(3600, 140), "db block gets from cache": wave(52_000, 90), "consistent gets from cache": wave(350_000, 170),
        }
        return [{"name": name, "value": 9_000_000 + int(value)} for name, value in values.items()]

    def _host(self, _):
        t = self._time()
        busy = 1600 * (.34 * t + .16 * 150 / 6.283 * (1 - math.cos(6.283 * t / 150)))
        return [{"name": "NUM_CPUS", "value": 16}, {"name": "BUSY_TIME", "value": 1000 + int(busy)},
                {"name": "IDLE_TIME", "value": 5000 + int(1600 * t - busy)}]

    def _active_sessions(self, _):
        counts = {}
        for row in self.sessions:
            if row["type"] == "USER" and row["status"] == "ACTIVE":
                group = "CPU" if row["state"] != "WAITING" else row["wait_class"]
                counts[group] = counts.get(group, 0) + 1
        if self.clock is not None:      # dữ liệu động để vẽ biểu đồ
            t = self.clock
            counts = {"CPU": 4 + round(2.4 * math.sin(t / 27)), "User I/O": 3 + round(2.6 * math.sin(t / 41 + 1)),
                      "Commit": 1 + round(math.sin(t / 15)), "Concurrency": max(0, round(1.7 * math.sin(t / 60))),
                      "Application": 3 if t > 240 else 0, "Network": 1}
        return [{"wait_class": name, "total": total} for name, total in counts.items() if total]

    def _session_counts(self, _):
        return [{"total": len(self.sessions), "users": sum(s["type"] == "USER" for s in self.sessions),
                 "blocked": sum(s["blocker"] is not None for s in self.sessions)}]

    def _limits(self, _):
        return [{"name": "processes", "used": 412, "peak": 655, "most": "800"}, {"name": "sessions", "used": 460, "peak": 702, "most": "1226"}]

    def _process_count(self, _):
        return [{"total": len(self.sessions)}]

    def _settings(self, _):
        return [{"name": name, "value": value} for name, value in self.settings.items()]

    def _sga(self, _):
        return [{"name": "Maximum SGA Size", "value": 12 * GB}, {"name": "Buffer Cache Size", "value": 8 * GB}, {"name": "Shared Pool Size", "value": 3 * GB}]

    def _pga(self, _):
        return [{"name": "allocated", "value": sum(row["pga"] for row in self.sessions)}, {"name": "aggregate PGA target parameter", "value": 4 * GB}]

    def _recovery_area(self, _):
        return [self.recovery] if self.recovery else []

    def _space_warning(self, binds):
        rows = [{"name": row["name"], "used_pct": row["most_pct"], "contents": row["contents"]} for row in self._spaces()
                if row["contents"] == "PERMANENT" and row["most_pct"] >= binds["b_least"]]
        return sorted(rows, key=lambda row: -row["used_pct"])

    # Phiên

    def _sessions(self, _):
        return self.sessions

    def _processes(self, _):
        return [row | {
            "pid": number, "pname": row["program"][-5:-1] if row["type"] == "BACKGROUND" else None, "background": "1" if row["type"] == "BACKGROUND" else None,
            "pga_used": row["pga"] * 3 // 4, "pga_peak": row["pga"] * 2, "tracefile": f"/u01/app/diag/rdbms/uat/UAT/trace/UAT_ora_{row['spid']}.trc",
        } for number, row in enumerate(self.sessions, 1)]

    def _myself(self, _):
        return [{"sid": 1999, "serial": 77, "machine": "may-cua-toi", "process": "4242"}]

    def _sql_text(self, binds):
        text = SQL.get(binds["b_sql_id"])
        return [{"full_text": text, "plan_hash": 1833546154, "executions": 1240, "elapsed": 86.4, "cpu": 31.2, "buffer_gets": 5_210_000,
                 "disk_reads": 48_200, "rows_processed": 9800, "schema_name": "APPS", "child": 0}] if text else []

    def _cursor_plan(self, binds):
        return [{"line": line} for line in (
            f"SQL_ID  {binds['b_sql_id']}, child number {binds['b_child']}", "-------------------------------------",
            "| Id  | Operation                    | Name                 | Rows  | Cost (%CPU)|",
            "|   0 | SELECT STATEMENT             |                      |       |   312 (100)|",
            "|   1 |  TABLE ACCESS BY INDEX ROWID | OE_ORDER_HEADERS_ALL |   120 |   312   (1)|",
            "|*  2 |   INDEX RANGE SCAN           | OE_ORDER_HEADERS_N2  |   120 |     4   (0)|")]

    def _session_waits(self, binds):
        return [
            {"event": "db file sequential read", "wait_class": "User I/O", "waits": 48_210, "seconds": 212.4, "average_ms": 4.4, "max_ms": 310},
            {"event": "log file sync", "wait_class": "Commit", "waits": 812, "seconds": 3.9, "average_ms": 4.8, "max_ms": 60},
        ]

    def _session_locks(self, binds):
        return [
            {"lock_type": "TM", "held": 3, "wanted": 0, "seconds": 640, "blocking": 0, "object_name": "INV.MTL_ONHAND_QUANTITIES_DETAIL"},
            {"lock_type": "TX", "held": 0, "wanted": 6, "seconds": 212, "blocking": 0, "object_name": None},
        ]

    def _session_cursors(self, binds):
        return [{"sql_id": key, "sql_text": text[:60], "cursor_type": "OPEN", "active_at": NOW} for key, text in SQL.items()]

    def _session_stats(self, binds):
        return [{"name": "CPU used by this session", "value": 21_400}, {"name": "physical reads", "value": 48_210}]

    # Khóa

    def _blocking(self, _):
        blockers = {row["blocker"] for row in self.sessions}
        return [row | {"wait_object": "INV.MTL_ONHAND_QUANTITIES_DETAIL" if row["blocker"] is not None else None}
                for row in self.sessions if row["blocker"] is not None or row["sid"] in blockers]

    def _locked_objects(self, _):
        holders = [row for row in self.sessions if row["sid"] in (418, 902, 511)]
        return [row | {"owner": "INV", "object_name": "INV.MTL_ONHAND_QUANTITIES_DETAIL", "object_type": "TABLE", "held": 3,
                       "started": NOW - dt.timedelta(minutes=11)} for row in holders]

    # SQL nặng, I/O

    def _top_sql(self, binds):
        return [{
            "sql_id": key, "sql_text": " ".join(text.split()), "executions": 1240 // n, "elapsed": 860.4 / n, "per_run": 860.4 / 1240,
            "cpu": 310.2 / n, "io_wait": 420.0 / n, "buffer_gets": 52_100_000 // n, "disk_reads": 482_000 // n, "rows_processed": 98_000 // n,
            "active_at": NOW - dt.timedelta(minutes=n), "plan_hash": 1833546154 + n, "schema_name": "APPS", "module": "e:ONT:frm:OEXOEORD",
        } for n, (key, text) in enumerate(SQL.items(), 1)]

    def _file_io(self, _):
        t = self._time()
        return [{
            "tablespace_name": row["tablespace"], "file_name": row["file_name"], "reads": int(90_000 + 310 * t / n), "writes": int(20_000 + 60 * t / n),
            "read_bytes": int((90_000 + 310 * t / n) * 16384), "write_bytes": int((20_000 + 60 * t / n) * 8192),
            "read_ms": (90_000 + 310 * t / n) * 5.2, "write_ms": (20_000 + 60 * t / n) * 1.4,
        } for n, row in enumerate(self.files, 1)]

    def _function_io(self, _):
        t = self._time()
        return [{"name": name, "reads": int(800_000 + r * t), "writes": int(300_000 + w * t), "read_bytes": int((800_000 + r * t) * 12_000),
                 "write_bytes": int((300_000 + w * t) * 9000)} for name, r, w in (
            ("Buffer Cache Reads", 2100, 0), ("Direct Reads", 380, 0), ("DBWR", 0, 520), ("LGWR", 2, 160), ("Archive Manager", 12, 9))]

    def _io_waits(self, _):
        t = self._time()
        return [{"name": name, "wait_class": group, "waits": int(500_000 + rate * t), "wait_ms": (500_000 + rate * t) * each} for name, group, rate, each in (
            ("db file sequential read", "User I/O", 1900, 4.6), ("db file scattered read", "User I/O", 210, 11.2),
            ("log file sync", "Commit", 41, 3.1), ("log file parallel write", "System I/O", 160, 1.2))]

    # Tablespace

    def _spaces(self):
        result = []
        for name, contents, bigfile in self.spaces:
            files = [f for f in self.files if f["tablespace"] == name]
            used, most = sum(f["used"] for f in files), sum(max(f["maxbytes"], f["bytes"]) for f in files)
            result.append({"name": name, "contents": contents, "bigfile": bigfile, "block_size": 8192, "status": "ONLINE",
                           "files": len(files), "bytes": sum(f["bytes"] for f in files), "most": most, "used": used,
                           "free": sum(f["bytes"] - f["used"] for f in files), "most_pct": 100 * used / most})
        return result

    def _tablespaces(self, _):
        return self._spaces()

    def _file_totals(self, _):
        return self._spaces()

    def _free_totals(self, _):
        return [row for row in self._spaces() if row["contents"] != "TEMPORARY"]

    def _temp_free(self, _):
        return [row for row in self._spaces() if row["contents"] == "TEMPORARY"]

    def _data_files(self, binds):
        return [f for f in self.files if f["tablespace"] == binds["b_name"]]

    _temp_files = _data_files

    def _free_by_file(self, binds):
        return [{"file_id": f["file_id"], "free": f["bytes"] - f["used"]} for f in self._data_files(binds) if f["bytes"] > f["used"]]

    def _big_segments(self, binds):
        return [{"owner": owner, "segment_name": name, "partition_name": None, "segment_type": kind, "bytes": size * GB, "extents": size * 16}
                for owner, name, kind, size in (("INV", "MTL_MATERIAL_TRANSACTIONS", "TABLE", 41), ("GL", "GL_JE_LINES", "TABLE", 28),
                                                ("XLA", "XLA_AE_LINES", "TABLE", 22), ("GL", "GL_JE_LINES_N1", "INDEX", 9))]

    def _file_settings(self, _):
        return [{"name": name, "value": self.parameters[name]} for name in ("db_create_file_dest", "db_files", "db_block_size")]

    def _file_count(self, _):
        return [{"total": len(self.files)}]

    def _disk_groups(self, _):
        return self.groups

    def _privileges(self, _):
        return [{"name": name} for name in self.privileges]

    # Undo, temp, redo

    def _undo_sessions(self, _):
        return [row | {"started": NOW - dt.timedelta(minutes=11 * n), "bytes": 180 * MB // n, "records": 912_000 // n}
                for n, row in enumerate((s for s in self.sessions if s["sid"] in (418, 902, 733)), 1)]

    def _undo_extents(self, _):
        return [{"tablespace_name": "APPS_UNDOTS1", "status": status, "bytes": size * GB, "extents": size * 50}
                for status, size in (("ACTIVE", 1), ("UNEXPIRED", 14), ("EXPIRED", 9))]

    def _undo_history(self, _):
        return [{"longest": 4210, "retention": 9000, "too_old": 2, "no_space": 0}]

    def _temp_sessions(self, _):
        return [row | {"tablespace_name": "TEMP", "kind": kind, "bytes": size * MB} for row, kind, size in (
            (self.sessions[-1], "SORT", 2300), (self.sessions[-2], "HASH", 640))]

    def _redo_groups(self, _):
        return [{"group_no": n, "thread_no": 1, "sequence_no": 48_110 + n, "bytes": 1 * GB, "archived": "NO" if n == 3 else "YES",
                 "status": "CURRENT" if n == 3 else "ACTIVE" if n == 2 else "INACTIVE", "first_time": NOW - dt.timedelta(minutes=25 * (3 - n)),
                 "member": f"/u0{m}/oradata/UAT/redo0{n}{'ab'[m - 1]}.log"} for n in (1, 2, 3) for m in (1, 2)]

    def _log_switches(self, binds):
        first = NOW.replace(hour=0, minute=0, second=0) - dt.timedelta(days=binds["b_days"])
        rows = []
        for index in range(24 * (binds["b_days"] + 1)):
            at = first + dt.timedelta(hours=index)
            busy = 9 if at.hour in (22, 23) else 4 if 8 <= at.hour <= 17 and at.weekday() < 5 else 1
            if at <= NOW and (total := round(busy * (.6 + .4 * math.sin(index * 1.7)))):
                rows.append({"at_hour": at, "total": total})
        return rows

    def _recovery_usage(self, _):
        return [{"file_type": "ARCHIVED LOG", "used_pct": 44.1, "reclaimable_pct": 10, "files": 290},
                {"file_type": "BACKUP PIECE", "used_pct": 8.9, "reclaimable_pct": 0, "files": 28}]

    # Tác vụ dài, tham số, alert log

    def _long_operations(self, _):
        return [{"sid": 733, "serial": 9021, "username": "APPS", "opname": opname, "target": target, "sofar": done, "totalwork": 48_000, "units": "Blocks",
                 "start_time": NOW - dt.timedelta(minutes=9), "last_update_time": NOW, "time_remaining": left, "elapsed_seconds": 540,
                 "message": f"{opname}: {target}: {done} out of 48000 Blocks done", "sql_id": "a8tq0cz3gfu5n", "done_pct": done / 480}
                for opname, target, done, left in (("Table Scan", "XLA.XLA_AE_LINES", 31_200, 290), ("Sort Output", None, 48_000, 0))]

    def _parameters(self, _):
        return [{"name": name, "value": value, "isdefault": "FALSE" if name in ("processes", "db_files") else "TRUE", "ismodified": "FALSE",
                 "issys_modifiable": "IMMEDIATE" if name == "open_cursors" else "FALSE", "isdeprecated": "FALSE", "description": f"mô tả của {name}"}
                for name, value in self.parameters.items()]

    def _alert_log(self, binds):
        return [{"at_time": NOW - dt.timedelta(minutes=7 * n), "message_type": kind, "message": text} for n, (kind, text) in enumerate((
            (5, "Thread 1 advanced to log sequence 48113 (LGWR switch)\n  Current log# 3 seq# 48113 mem# 0: /u01/oradata/UAT/redo03a.log\n"),
            (3, "Errors in file /u01/app/diag/rdbms/uat/UAT/trace/UAT_ora_21877.trc:\nORA-01555: snapshot too old: rollback segment number 12\n"),
            (5, "Archived Log entry 96120 added for T-1.S-48112\n"),
        ), 1)]


def _sessions() -> list[dict]:
    people = [
        # sid, serial, trạng thái, user máy, máy, chương trình, module, action, client, sự kiện, loại chờ, giây, sql, chặn bởi
        (418, 3307, "INACTIVE", "applmgr", "ebs-uat-app", "frmweb@ebs-uat-app", "e:INV:frm:INVTTMTX", "INV/KHO_HN", "KHO.HN", "SQL*Net message from client", "Idle", 640, None, None),
        (902, 1155, "ACTIVE", "applmgr", "ebs-uat-app", "frmweb@ebs-uat-app", "e:INV:frm:INVTTMTX", "INV/KHO_HCM", "KHO.HCM", "enq: TX - row lock contention", "Application", 212, "d2m5k7xw1r4pa", 418),
        (511, 7741, "ACTIVE", "applmgr", "ebs-uat-app", "STANDARD@ebs-uat-app", "e:INV:cp:INVLCMRP", "Concurrent Request", "SYSADMIN", "enq: TX - row lock contention", "Application", 95, "d2m5k7xw1r4pa", 902),
        (733, 9021, "ACTIVE", "applmgr", "ebs-uat-app", "STANDARD@ebs-uat-app", "e:SQLGL:cp:GLPPOS", "Concurrent Request", "SYSADMIN", "db file sequential read", "User I/O", 0, "a8tq0cz3gfu5n", None),
        (640, 288, "ACTIVE", "applmgr", "ebs-uat-app", "JDBC Thin Client", "e:ONT:bes:oracle.apps", "", "", "log file sync", "Commit", 0, "4rn8vjw2kc9xd", None),
        (155, 60214, "INACTIVE", "ketoan03", "PC-KETOAN-03", "plsqldev.exe", "PL/SQL Developer", "SQL Window", "", "SQL*Net message from client", "Idle", 5210, None, None),
        (276, 4410, "ACTIVE", "devops", "PC-DEV-07", "sqlplus@PC-DEV-07", "SQL*Plus", "", "", "db file scattered read", "User I/O", 0, "7ws837zynp1zv", None),
    ]
    rows = [{
        "sid": sid, "serial": serial, "username": "APPS", "status": status, "type": "USER", "osuser": osuser, "machine": machine, "program": program,
        "module": module, "action": action, "client_id": client, "logon_time": NOW - dt.timedelta(minutes=37 + sid), "call_seconds": seconds or 3,
        "sql_id": sql, "child": 0 if sql else None, "prev_sql_id": "9babjv8yq8ru3", "prev_child": 0, "event": event, "wait_class": group,
        "state": "WAITING", "wait_seconds": seconds, "blocker": blocker, "blocker_instance": None, "server": "DEDICATED", "service_name": "UAT",
        "process": f"{sid * 7}:1", "spid": str(20_000 + sid), "pga": (sid % 9 + 2) * 6 * MB, "disk_reads": sid * 91, "logical_reads": sid * 18_300,
    } for sid, serial, status, osuser, machine, program, module, action, client, event, group, seconds, sql, blocker in people]
    for number in range(24):
        rows.append(rows[number % 2 and 5 or 0] | {
            "sid": 1000 + 13 * number, "serial": 300 + number * 71, "status": "INACTIVE", "blocker": None, "sql_id": None, "child": None,
            "program": "JDBC Thin Client", "module": "e:FND:wf:oracle.apps.fnd", "action": "", "client_id": "", "event": "SQL*Net message from client",
            "wait_class": "Idle", "wait_seconds": 60 * number, "call_seconds": 60 * number, "process": f"{9000 + number}",
            "spid": str(30_000 + number), "logical_reads": 4000 * number, "disk_reads": 12 * number, "pga": (3 + number % 5) * MB,
        })
    for number, name in enumerate(("PMON", "SMON", "DBW0", "LGWR", "CKPT", "MMON", "ARC0", "ARC1"), 1):
        rows.append(rows[0] | {
            "sid": number, "serial": 1, "username": None, "status": "ACTIVE", "type": "BACKGROUND", "osuser": "oracle", "machine": "ebs-uat-db",
            "program": f"oracle@ebs-uat-db ({name})", "module": None, "action": None, "client_id": None, "sql_id": None, "child": None, "prev_sql_id": None,
            "prev_child": None, "event": "rdbms ipc message", "wait_class": "Idle", "wait_seconds": 2, "blocker": None, "process": str(1000 + number),
            "spid": str(1000 + number), "pga": 9 * MB, "logon_time": NOW - dt.timedelta(days=12),
        })
    return rows


_SPACES = (
    ("SYSTEM", "PERMANENT", "NO"), ("SYSAUX", "PERMANENT", "NO"), ("APPS_TS_TX_DATA", "PERMANENT", "NO"), ("APPS_TS_TX_IDX", "PERMANENT", "NO"),
    ("APPS_TS_MEDIA", "PERMANENT", "NO"), ("APPS_TS_ARCHIVE", "PERMANENT", "YES"), ("APPS_UNDOTS1", "UNDO", "NO"), ("TEMP", "TEMPORARY", "NO"),
)


def _file(space: str, path: str, size: int, used: int, number: int, most: int = 32767 * MB) -> dict:
    return {"tablespace": space, "file_name": path, "bytes": size, "used": used, "file_id": number, "maxbytes": most,
            "autoextensible": "YES" if most else "NO", "increment_by": 12_800 if most else 0, "status": "AVAILABLE", "online_status": "ONLINE"}


def _files() -> list[dict]:
    files = []
    for space, base, sizes in (
        ("SYSTEM", "system", ((14, 12.6),)), ("SYSAUX", "sysaux", ((10, 7.1),)),
        ("APPS_TS_TX_DATA", "a_txn_data", ((31.99, 31.9), (31.99, 31.9), (31.99, 31.6), (31, 29.2))),
        ("APPS_TS_TX_IDX", "a_txn_ind", ((31.99, 30.2), (31.99, 28.4), (24, 20.6))), ("APPS_TS_MEDIA", "a_media", ((22, 17.3),)),
        ("APPS_TS_ARCHIVE", "a_archive", ((64, 41),)), ("APPS_UNDOTS1", "undo", ((24, 23.8),)), ("TEMP", "temp", ((16, 3.0),)),
    ):
        for number, (size, used) in enumerate(sizes, 1):
            most = 32 * 1024 * GB if space == "APPS_TS_ARCHIVE" else 32767 * MB
            files.append(_file(space, f"/u01/oradata/UAT/{base}{number:02d}.dbf", int(size * GB), int(used * GB), len(files) + 1, most))
    return files
