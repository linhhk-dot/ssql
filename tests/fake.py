"""Database giả cho test giao diện. Trả lời theo mẫu câu SQL, không phải Oracle thật."""

from __future__ import annotations

import datetime as dt
import re
import threading
import time
from decimal import Decimal
from types import SimpleNamespace

from fake_monitor import FakeMonitor
from ssql.core.splitter import parse_unit
from ssql.db.backend import DbError

SPEC = "PACKAGE xx_order_pkg AS\n  FUNCTION get_total(p_id NUMBER) RETURN NUMBER;\nEND xx_order_pkg;\n"
BODY = (
    "PACKAGE BODY xx_order_pkg AS\n\n  FUNCTION get_total(p_id NUMBER) RETURN NUMBER IS\n    l_total NUMBER;\n"
    "  BEGIN\n    SELECT SUM(ordered_quantity * unit_selling_price)\n      INTO l_total\n      FROM oe_order_lines_all\n"
    "     WHERE header_id = p_id;\n    RETURN NVL(l_total, 0);\n  END get_total;\n\nEND xx_order_pkg;\n"
)
COLUMNS = [
    ("HEADER_ID", "NUMBER"), ("ORDER_NUMBER", "NUMBER"), ("ORDERED_DATE", "DATE"),
    ("FLOW_STATUS_CODE", "VARCHAR2"), ("CUST_PO_NUMBER", "VARCHAR2"), ("AMOUNT", "NUMBER"),
]


def order_rows(count: int = 1000) -> list[tuple]:
    status = ("BOOKED", "ENTERED", "CLOSED", "CANCELLED")
    return [
        (
            Decimal(100000 + i), Decimal(2600000 + i), dt.datetime(2026, 12, 1 + i % 24, i % 9, 0),
            status[i % 4], None if i % 3 else f"PO-{i:05d}", Decimal(i * 1250000) / 100,
        )
        for i in range(count)
    ]


class FakeDatabase:
    """Dữ liệu dùng chung cho mọi kết nối giả."""

    def __init__(self) -> None:
        self.sources = {
            ("APPS", "XX_ORDER_PKG", "PACKAGE"): SPEC,
            ("APPS", "XX_ORDER_PKG", "PACKAGE BODY"): BODY,
        }
        self.errors: dict[tuple, list[tuple]] = {}
        self.objects = [
            ("OE_ORDER_HEADERS_ALL", "TABLE", "VALID"), ("OE_ORDER_LINES_ALL", "TABLE", "VALID"),
            ("XX_ORDER_PKG", "PACKAGE", "VALID"), ("XX_OLD_PKG", "PACKAGE", "INVALID"),
        ]
        self.log: list[str] = []
        self.commits = self.rollbacks = 0
        self.fail_connect: DbError | None = None
        self.misuse: list[str] = []     # những lần gọi mà driver thật sẽ từ chối
        self.open_cursors = self.open_connections = self.logins = 0
        self.gate: threading.Event | None = None    # đặt vào thì lần đăng nhập nào cũng chờ tới khi nó mở
        self.refused: dict[str, str] = {}           # tên view hoặc gói -> mã lỗi khi user này đụng tới
        self.java_names: dict[str, str] = {}        # tên rút gọn trong từ điển -> tên đầy đủ
        self.details = {
            "db_links": [("KHO_RO", "(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=kho.local)(PORT=1521))(CONNECT_DATA=(SERVICE_NAME=KHO)))", "01/12/2026 08:00")],
            "queues": [("XX_ORDER_QT", "NORMAL_QUEUE", "  YES  ", "  NO   ", "5", None)],
            "scheduler_jobs": [("SCHEDULED", "begin\n  xx_order_pkg.don_dep;\nend;", "FREQ=DAILY;BYHOUR=2", None, "26/12/2026 02:00:00", "0", "0", None)],
        }
        self.monitor = FakeMonitor()

    def connect(self, spec):
        self.logins += 1
        if self.gate:
            self.gate.wait(5)
        if self.fail_connect:
            raise self.fail_connect
        return FakeConnection(self, spec.user.upper(), spec.descriptor)


class FakeConnection:
    version = "19.0.0.0.0"
    driver = "giả"

    def __init__(self, database: FakeDatabase, user: str, place: str = "") -> None:
        self.database, self.username, self.place = database, user, place
        self.pending = self.closed = False
        self.output: list[str] = []
        self.output_error: DbError | None = None
        self.interrupt = threading.Event()
        database.open_connections += 1

    def cursor(self):
        return FakeCursor(self)

    def new_var(self, cursor, type_name, size=0):
        return FakeVar(type_name)

    def array_var(self, cursor, count):
        return FakeVar("ARRAY")

    def commit(self):
        self.pending = False
        self.database.commits += 1

    def rollback(self):
        self.pending = False
        self.database.rollbacks += 1

    def cancel(self):
        self.interrupt.set()

    def close(self):
        self.closed = True
        self.database.open_connections -= 1

    def in_transaction(self):
        return self.pending

    def convert_error(self, error):
        return error


class FakeVar:
    def __init__(self, type_name):
        self.type, self.value = type_name, None

    def setvalue(self, position, value):
        self.value = value

    def getvalue(self):
        return self.value


def described(names):
    return [(name, SimpleNamespace(name=f"DB_TYPE_{kind}")) for name, kind in names]


_NOT_CODE = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/|\"[^\"]*\"", re.S)


class FakeCursor:
    """Theo đúng luật của python-oracledb: đóng hai lần, dùng sau khi đóng, đọc dòng của
    câu không phải truy vấn, thừa hoặc thiếu biến bind đều là lỗi."""

    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection
        self.database = connection.database
        self.is_open = True
        self.database.open_cursors += 1
        self.description = self.warning = None
        self.rowcount = 0
        self.arraysize = self.prefetchrows = 100
        self._rows: list[tuple] = []
        self._prepared = ""

    def _refuse(self, message):
        self.database.misuse.append(message)
        raise DbError(message)

    def _verify_open(self):
        if not self.is_open:
            self._refuse("DPY-1006: cursor is not open")

    def _verify_binds(self, sql, binds):
        if sql.lstrip()[:6].lower() == "create":
            wanted = set()
        else:
            wanted = {name.upper() for name in re.findall(r"(?<![:\w]):(\w+)", _NOT_CODE.sub(" ", sql))}
        given = {name.upper() for name in binds}
        if given - wanted:
            self._refuse(f"ORA-01036: illegal variable name/number {sorted(given - wanted)}")
        if wanted - given:
            self._refuse(f"ORA-01008: not all variables bound {sorted(wanted - given)}")

    def prepare(self, sql):
        self._verify_open()
        self._prepared = sql

    def bindnames(self):
        self._verify_open()
        return list(dict.fromkeys(name.upper() for name in re.findall(r":(\w+)", self._prepared)))

    def fetchmany(self, count):
        self._verify_open()
        if self.description is None:
            self._refuse("DPY-1003: the executed statement does not return rows")
        rows, self._rows = self._rows[:count], self._rows[count:]
        if any(isinstance(row, Exception) for row in rows):
            raise next(row for row in rows if isinstance(row, Exception))
        return rows

    def fetchall(self):
        return self.fetchmany(len(self._rows))

    def close(self):
        self._verify_open()
        self.is_open = False
        self.database.open_cursors -= 1

    def _answer(self, rows, names=None):
        self._rows = list(rows)
        width = len(rows[0]) if rows else 1
        self.description = described(names or [(f"C{i}", "VARCHAR") for i in range(width)])

    def execute(self, sql, binds=None):
        self._verify_open()
        sql = sql or self._prepared
        binds = binds or {}
        self._verify_binds(sql, binds)
        self.description = self.warning = None
        database, flat = self.database, " ".join(sql.lower().split())
        database.log.append(sql)
        get = lambda name: binds.get(f"b_{name}")
        if delay := re.search(r"/\* cho_(\d+) \*/", flat):     # câu chạy mất bấy nhiêu phần nghìn giây
            time.sleep(int(delay[1]) / 1000)
        if "dbms_output.enable" in flat:
            return
        if answer := database.monitor.answer(sql, binds):
            rows, names = answer
            self._answer(rows, [(name.upper(), "VARCHAR") for name in names])
            return
        if re.match(r"alter (tablespace|database|system) |create tablespace ", flat):
            database.monitor.run(sql)
            return
        if "dbms_output.get_lines" in flat:
            if self.connection.output_error:
                raise self.connection.output_error
            lines, self.connection.output = self.connection.output, []
            binds["b_lines"].value, binds["b_count"].value = lines, len(lines)
        elif "sys_context" in flat:
            self._answer([("UAT", "ebs-uat-db")])
        elif "from all_users" in flat:
            self._answer([("APPS",), ("ONT",), ("PO",)])
        elif "from all_source" in flat:
            text = database.sources.get((get("owner"), get("name"), get("type")), "")
            self._answer([(line,) for line in text.splitlines(keepends=True)])
        elif "from all_errors" in flat:
            self._answer(database.errors.get((get("owner"), get("name"), get("type")), []))
        elif "from all_tab_columns" in flat:
            known = get("name") == "OE_ORDER_HEADERS_ALL"
            sizes = {"NUMBER": (22, None, None, 0, None), "DATE": (7, None, None, 0, None), "VARCHAR2": (30, None, None, 30, "B")}
            self._answer([(n, t, *sizes[t], "N" if n == "HEADER_ID" else "Y", None) for n, t in COLUMNS] if known else [])
        elif flat.startswith("select distinct object_id from all_procedures"):
            self._answer([(Decimal(1000 + i),) for i, (n, t, _) in enumerate(self.database.objects)
                          if n == get("name") and t in ("PACKAGE", "TYPE", "PROCEDURE", "FUNCTION")])
        elif "from all_procedures" in flat:
            self._answer([("GET_TOTAL", 1)] if get("name") == "XX_ORDER_PKG" else [])
        elif "from all_arguments" in flat:
            self._answer([
                (None, "NUMBER", "OUT", None, None, None, "N", None), ("P_ID", "NUMBER", "IN", None, None, None, "N", None),
            ])
        elif refused := next((code for name, code in database.refused.items() if name in flat), ""):
            raise DbError(f"{refused}: không được dùng")
        elif view := re.search(r"from (?:dba|user|all)_(db_links|queues|scheduler_jobs)\b", flat):
            kind = {"db_links": "DATABASE LINK", "queues": "QUEUE"}.get(view[1])
            self._answer(self._named(get, kind) if ":b_pattern" in flat else database.details[view[1]])
        elif "from all_objects" in flat:
            self._objects(flat, get)
        elif re.search(r"from all_\w+", flat):
            self._answer([])
        elif "dbms_metadata" in flat:
            self._answer([(f"CREATE {get('type')} {get('name')}",)])
        elif "khong_co" in flat:
            before = sql[: sql.lower().index("khong_co")]
            raise DbError("ORA-00942: table or view does not exist", len(before.encode()))     # Oracle đếm theo byte
        elif "ngat_mang" in flat:
            raise DbError("DPY-4011: the database or network closed the connection")
        elif flat.startswith(("delete from plan_table", "explain plan")):
            self.connection.pending = True
        elif "from plan_table" in flat:
            self._answer([
                (0, None, "SELECT STATEMENT", None, 312, 1000, 52000, None, None),
                (1, 0, "HASH JOIN", None, 312, 1000, 52000, '"H"."HEADER_ID"="L"."HEADER_ID"', None),
                (2, 1, "TABLE ACCESS BY INDEX ROWID", "ONT.OE_ORDER_HEADERS_ALL", 12, 1000, 26000, None, None),
                (3, 2, "INDEX RANGE SCAN", "ONT.OE_ORDER_HEADERS_N2", 3, 1000, None, '"H"."ORDERED_DATE">=:B1', None),
                (4, 1, "TABLE ACCESS FULL", "ONT.OE_ORDER_LINES_ALL", 298, 48000, 1200000, None, '"L"."CANCELLED_FLAG"=\'N\''),
            ])
        elif "dbms_xplan" in flat:
            self._answer([("Plan hash value: 1",)])
        elif "cham" in flat:
            if self.connection.interrupt.wait(5):
                self.connection.interrupt.clear()
                raise DbError("ORA-01013: user requested cancel of current operation")
            self._answer([(1,)])
        elif flat.startswith("create"):
            self._compile(sql)
        elif flat.startswith(("select", "with", "(")):
            sizes = {"rong": 0, "vai_dong": 3, "vua_mot_trang": 200}
            count = next((size for table, size in sizes.items() if table in flat), 1000)
            rows = order_rows(count)
            if "hong_giua_chung" in flat:
                rows[250] = DbError("ORA-01722: invalid number")
            self._answer(rows, [(n, t.replace("VARCHAR2", "VARCHAR")) for n, t in COLUMNS])
        elif flat.startswith(("insert", "update", "delete", "merge")):
            self.connection.pending, self.rowcount = True, 3
        elif flat.startswith(("begin", "declare")):
            self._block(sql, binds)
        time.sleep(0)

    def _named(self, get, kind, titles=None):
        """(tên, trạng thái) của các đối tượng một loại, theo bộ lọc."""
        pattern = re.compile(get("pattern").replace("\\_", "_").replace("%", ".*") + "$")
        found = [((titles or {}).get(n, n), s) for n, t, s in self.database.objects if t == kind and get("owner") == "APPS"]
        return sorted(item for item in found if pattern.match(item[0].upper()))

    def _objects(self, flat, get):
        objects = self.database.objects
        if "object_name = :b_name" in flat:
            self._answer([("APPS", n, t, s) for n, t, s in objects if n == get("name") and get("owner") == "APPS"])
            return
        if get("type"):
            self._answer(self._named(get, get("type"), self.database.java_names if "dbms_java" in flat else None))
        else:
            pattern = re.compile(get("pattern").replace("\\_", "_").replace("%", ".*") + "$")
            self._answer([(n, t) for n, t, _ in objects if pattern.match(n) and get("owner") == "APPS"])

    def _compile(self, sql):
        self.connection.pending = False
        header = parse_unit(sql)
        if header is None:
            return
        key = (header.owner or self.connection.username, header.name, header.type)
        stored = sql[header.type_offset :]
        self.database.sources[key] = stored
        rows = []
        for number, line in enumerate(stored.split("\n"), 1):
            if "loi_o_day" in line:
                rows.append((number, line.index("loi_o_day") + 1, "PLS-00201: identifier 'LOI_O_DAY' must be declared", "ERROR"))
                rows.append((number, line.index("loi_o_day") + 1, "PL/SQL: Statement ignored", "ERROR"))
        self.database.errors[key] = rows
        self.warning = DbError("DPY-7000: creation succeeded with compilation errors") if rows else None

    def _block(self, sql, binds):
        if "raise_loi" in sql:
            line = sql[: sql.index("raise_loi")].count("\n") + 1
            raise DbError(f"ORA-06550: line {line}, column 3:\nPLS-00201: identifier 'RAISE_LOI' must be declared")
        if "dung_giua_chung" in sql:
            before = sql[: sql.index("dung_giua_chung")]
            self.connection.output += re.findall(r"put_line\('([^']*)'\)", before)
            raise DbError(f"ORA-01403: no data found\nORA-06512: at line {before.count(chr(10)) + 1}")
        self.connection.output += re.findall(r"put_line\('([^']*)'\)", sql)
        for name, variable in binds.items():
            if variable.type == "CURSOR" and "khong_mo" in sql:
                variable.value = UnopenedCursor(self.connection)
            elif variable.type == "CURSOR":
                variable.value = FakeCursor(self.connection)
                variable.value._answer(order_rows(5), COLUMNS)
            elif name == "RESULT":
                variable.value = Decimal("1250000")


class UnopenedCursor(FakeCursor):
    """REF CURSOR mà thủ tục không mở."""

    @property
    def description(self):
        raise DbError("ORA-24338: statement handle not executed")

    @description.setter
    def description(self, value):
        pass
