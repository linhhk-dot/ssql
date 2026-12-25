"""Trả lời các câu của phần tự kiểm tra đúng như Oracle thật phải trả lời.

``spoil`` đổi câu trả lời để xem mục kiểm tra có nhận ra chỗ sai không.
"""

import datetime as dt
import re
from decimal import Decimal
from types import SimpleNamespace

from fake import FakeConnection, FakeCursor, FakeDatabase
from ssql.core.splitter import parse_unit
from ssql.db import selfcheck
from ssql.db.backend import DbError
from ssql.db.selfcheck import WORDS

VALUES = [
    Decimal("9" * 38), Decimal("0.1"), Decimal("-1234.5"), Decimal(7), 1.5, dt.datetime(2026, 12, 24, 13, 45, 9), dt.datetime(2026, 12, 24),
    dt.datetime(2026, 12, 24, 13, 45, 9, 123456), dt.datetime(2026, 12, 24, 13, 45, 9), dt.timedelta(seconds=3661),
    SimpleNamespace(years=1, months=2), bytes.fromhex("DEADBEEF"), "abc", None,
]
MISSING = "khong_co_ham_nay"
ADMIN = [       # (tên, câu lệnh, Oracle trả lời gì khi tên không có thật)
    ("add file", r"alter tablespace ssql_thu_\w+ add (data|temp)file '/ssql_khong_co/\S+' size \d+[mg] autoextend on next \d+m maxsize (\d+m|unlimited)$",
     "ORA-00959: tablespace 'SSQL_THU' does not exist"),
    ("change file", r"alter database (data|temp)file '/ssql_khong_co/\S+' (resize \d+m|autoextend (off|on next \d+m maxsize (\d+m|unlimited)))$",
     "ORA-01516: nonexistent log file, data file, or temporary file in the current container"),
    ("create space", r"create tablespace ssql_thu_\w+ datafile '/ssql_khong_co/\S+' size \d+m autoextend on next \d+m maxsize \d+m$",
     "ORA-01119: error in creating database file\nORA-27040: file create error, unable to create file"),
    ("kill", r"alter system kill session '1999,78' immediate$", "ORA-00030: User session ID does not exist."),
]


OUTPUT_ID = 5000        # số của SYS.DBMS_OUTPUT


class HonestDatabase(FakeDatabase):
    def __init__(self) -> None:
        super().__init__()
        self.tables: dict[str, list[tuple]] = {}
        self.spoil = lambda what, answer: answer
        self.objects += [("T_THUONG", kind, "VALID") for kind in (
            "VIEW", "SEQUENCE", "TYPE", "DATABASE LINK", "QUEUE", "JOB", "JAVA SOURCE", "JAVA CLASS", "JAVA RESOURCE")]
        self.sources["APPS", "T_THUONG", "TYPE"] = "type t_thuong as object (n number)"

    def connect(self, spec):
        super_connection = super().connect(spec)
        super_connection.__class__ = HonestConnection
        super_connection.added = []
        return super_connection


class HonestConnection(FakeConnection):
    def cursor(self):
        return HonestCursor(self)

    def commit(self):
        for name, row in self.added:
            self.database.tables[name].append(row)
        self.added = []
        super().commit()

    def rollback(self):
        self.added = []
        super().rollback()


class HonestCursor(FakeCursor):
    def execute(self, sql, binds=None):
        text, values = sql or self._prepared, binds or {}
        found = self._special(" ".join(text.split()), text, values)
        if not found:
            super().execute(sql, binds)
            return
        self._verify_open()
        self._verify_binds(text, values)
        self.database.log.append(text)
        self.description = self.warning = None
        what, answer = found
        answer = self.database.spoil(what, answer)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer()
        else:
            self._answer(answer)

    def _special(self, flat, text, binds):
        """(tên của câu, các dòng trả về hoặc việc phải làm); None nếu không phải câu của phần tự kiểm tra."""
        lower, database, connection = flat.lower(), self.database, self.connection
        if "nls_database_parameters" in lower:
            return "charset", [("AL32UTF8",)]
        if lower.startswith("select :b_words"):
            return "words", [(binds["b_words"], WORDS, WORDS)]
        if lower.startswith("select rpad("):
            return "full", [("ắ" * 1333, "ắắắ", "ắắ", "ắ", "ắắắ")]
        if lower.startswith("select utl_raw.cast_to_varchar2"):
            return "cut", [("A\ufffd",)]
        if "from all_views" in lower:
            return "view text", [("select o.name\n  from sys.obj$ o",)]
        if "to_binary_double" in lower:
            return "types", [tuple(VALUES)]
        if match := re.match(r"select level n from dual (?:where (\d+) > 0 )?connect by level <= (\d+)$", lower):
            return "levels", [(Decimal(n),) for n in range(1, int(match[2]) + 1)] if match[1] != "0" else []
        if "khong_co_cot" in lower:
            before = text[: text.index("khong_co_cot")]
            return "position", DbError('ORA-00904: "KHONG_CO_COT": invalid identifier', len(before.encode()))
        if lower == "select sys_context('userenv', 'sid') from dual":
            return "sid", [("1999",)]
        if "min(tablespace_name) from dba_temp_files" in lower:
            return "temp name", [("TEMP",)]
        if admin := next((item for item in ADMIN if re.match(item[1], lower)), None):
            return admin[0], DbError(admin[2])
        if "all_tab_columns" in lower and binds["b_name"] == "DUAL":
            return "dual", [("DUMMY", "VARCHAR2", 1, None, None, 1, "B", "Y", None)]
        if "all_arguments" in lower and binds["b_id"] in (OUTPUT_ID, OUTPUT_ID + 1):
            return "arguments", [] if binds["b_id"] != OUTPUT_ID else [("LINE", "VARCHAR2", "OUT", None, None, None, "N", None), ("STATUS", "NUMBER", "OUT", None, None, None, "N", None)]
        if "dbms_output" in map(str.lower, map(str, binds.values())) or "DBMS\\_OUTP%" in binds.values():
            return self._package(lower)
        if lower.startswith(("begin", "declare")) and "get_lines" not in lower and "enable" not in lower:
            return self._run_block(text, binds)
        if match := re.match(r"(create or replace|create|insert|drop|select id, ten|explain plan).*?(ssql_thu_[a-z]+_[tpg])", lower):
            return self._temporary(match[1], match[2].upper(), text, binds)
        if "plan_table_output from table(dbms_xplan.display('plan_table'" in lower:
            return "xplan", [(f"|   1 |  TABLE ACCESS FULL| {next(iter(database.tables), 'T')} |",)]
        if "all_procedures" in lower and re.match(r"SSQL_THU_\w+_P$", binds["b_name"]):
            return "members", [("TINH", 1)]
        if "all_objects" in lower and "escape" in lower and "SSQL" in binds["b_pattern"]:
            prefix = binds["b_pattern"].replace("\\", "").rstrip("%")
            names = [*database.tables, *(key[1] for key in database.sources)]
            return "leftovers", [(name, "TABLE") for name in dict.fromkeys(names) if name.startswith(prefix)]
        if lower.startswith("select sys_context") or connection.closed:
            return None
        return None

    def _package(self, lower):
        if "_synonyms" in lower:
            return "synonym", [("SYS", "DBMS_OUTPUT")]
        if "distinct object_id from all_procedures" in lower:      # trong PDB có cả số không có trong ALL_ARGUMENTS
            return "object id", [(OUTPUT_ID + 1,), (OUTPUT_ID,)]
        if "all_procedures" in lower:
            return "procedures", [("GET_LINE", 5), ("PUT_LINE", 3)]
        if "escape" in lower:
            return "names", [("DBMS_OUTPUT", "PACKAGE")]
        self.connection.asked = not getattr(self.connection, "asked", False)      # lần đầu gặp synonym, lần sau gặp package
        return "resolve", [("PUBLIC", "DBMS_OUTPUT", "SYNONYM", "VALID") if self.connection.asked else ("SYS", "DBMS_OUTPUT", "PACKAGE", "VALID")]

    def _run_block(self, text, binds):
        connection = self.connection
        if MISSING in text:
            line = text[: text.index(MISSING)].count("\n") + 1
            column = text.index(MISSING) - text.rindex("\n", 0, text.index(MISSING))
            return "block", DbError(f"ORA-06550: line {line}, column {column}:\nPLS-00201: identifier 'KHONG_CO_HAM_NAY' must be declared")
        if "raise_application_error" in text:
            connection.output += ["trước"]
            return "raise", DbError("ORA-20001: thử\nORA-06512: at line 3")
        if "rpad('x', 20000" in text:
            return "output", lambda: connection.output.extend(self.database.spoil("lines", [WORDS, "", "x" * 20000, *map(str, range(1, 251))]))
        if "het date" in text:
            return "endless", self._run_until_stopped
        values = {name.lower(): variable for name, variable in binds.items()}

        def work():
            if "so" in values:
                values["so"].value = Decimal(int(values["so"].value * 2))
                values["chu"].value += " đủ"
                values["ngay"].value += dt.timedelta(days=1)
                values["rong"].value = None
            elif "rc" in values:
                cut = "cast_to_varchar2" in text
                values["rc"].value = HonestCursor(connection)
                values["rc"].value._answer([("A\ufffd",)] if cut else [(Decimal(n),) for n in range(1, 6)])
                if cut:
                    values["chu"].value = "A\ufffd"
                    connection.output.append("A\ufffd")
            elif "lon" in values:
                values["lon"].value = "x" * 30000 + "y" * 30000
            elif "kq" in values:
                values["kq"].value = Decimal(42)
            self.database.spoil("binds", values)

        return "work", work

    def _run_until_stopped(self):
        if self.connection.interrupt.wait(5):
            self.connection.interrupt.clear()
            raise DbError("ORA-01013: user requested cancel of current operation")

    def _temporary(self, verb, name, text, binds):
        database, connection = self.database, self.connection
        if verb == "create":
            return "create table", lambda: database.tables.update({name: []})
        if verb == "insert":
            def insert():
                connection.added.append((name, (binds["b_id"], binds["b_ten"])))
                connection.pending, self.rowcount = True, 1

            return "insert", insert
        if verb == "select id, ten":
            return "rows", [*database.tables[name], *(row for table, row in connection.added if table == name)]
        if verb == "explain plan":
            return "explain", lambda: setattr(connection, "pending", True)
        if verb == "drop":
            return "drop", lambda: self._drop(name)
        return "compile", lambda: self._compile_unit(text)

    def _drop(self, name):
        keys = [key for key in self.database.sources if key[1] == name]
        if name not in self.database.tables and not keys:
            code = {"T": "ORA-00942: table or view does not exist", "P": "ORA-04043: object does not exist"}
            raise DbError(code.get(name[-1], "ORA-04080: trigger does not exist"))
        self.database.tables.pop(name, None)
        for key in keys:
            del self.database.sources[key]

    def _compile_unit(self, text):
        """Oracle đếm dòng từ chữ PACKAGE, còn với trigger thì từ thân trigger."""
        header = parse_unit(text)
        start = header.body_offset if header.type == "TRIGGER" else header.type_offset
        stored = text[start:]
        self.database.sources["APPS", header.name, header.type] = text[header.type_offset :]
        errors = []
        if MISSING in stored:
            before = stored[: stored.index(MISSING)]
            line, column = before.count("\n") + 1, len(before) - before.rfind("\n")
            errors = [(line, column, "PLS-00201: identifier 'KHONG_CO_HAM_NAY' must be declared", "ERROR"),
                      (line, 3, "PL/SQL: Statement ignored", "ERROR")]
        self.database.errors["APPS", header.name, header.type] = self.database.spoil("errors", errors)
        self.warning = DbError("DPY-7000: creation succeeded with compilation errors") if errors else None


__all__ = ["HonestDatabase", "selfcheck"]
