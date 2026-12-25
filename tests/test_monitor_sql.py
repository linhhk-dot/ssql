"""Kiểm tra các câu truy vấn giám sát với danh sách cột trong tài liệu Oracle."""

import re
import sqlite3

import pytest

from oracle_views import LATER, RESERVED, VIEWS
from ssql.core.lexer import code_tokens
from ssql.core.splitter import QUERY, split
from ssql.db import monitor

QUERIES = {name: value for name, value in vars(monitor).items() if isinstance(value, str) and value.startswith("\nselect")}
_FROM = re.compile(r"\b(?:from|join)\s+([\w$#]+)\s+(\w+)\b", re.I)


def text_only(sql):
    return re.sub(r"'[^']*'", "''", sql.lower())


def test_every_query_is_listed():
    assert len(QUERIES) >= 40


@pytest.mark.parametrize("name", QUERIES)
def test_only_reads(name):
    statements = split(QUERIES[name].replace("{order}", "r.cpu"))
    assert [s.kind for s in statements] == [QUERY]
    words = {t.text.lower() for t in code_tokens(QUERIES[name])}
    assert not words & {"insert", "update", "delete", "merge", "alter", "drop", "create", "begin", "for"}


@pytest.mark.parametrize("name", QUERIES)
def test_columns_exist_in_the_documentation(name):
    sql = text_only(QUERIES[name].replace("{order}", "r.cpu"))
    sources = {alias: view for view, alias in _FROM.findall(sql)}
    used = re.findall(r"\b([a-z])\.([\w$#]+)", sql)
    assert used or "count(*)" in sql
    # Bí danh của truy vấn con: cột của nó là bí danh đặt trong select bên trong.
    inner = set(re.findall(r"([\w$#]+)(?=\s*(?:,|\n\s*from|\s+from))", sql))
    for alias, column in used:
        view = sources.get(alias)
        if view:
            assert view in VIEWS, view
            assert column in VIEWS[view], f"{view}.{column}"
            assert column not in LATER, f"{view}.{column} chỉ có từ bản 12"
        elif "table(dbms_xplan" not in sql:
            assert column in inner, f"{alias}.{column}"


@pytest.mark.parametrize("name", QUERIES)
def test_aliases_are_not_reserved_words(name):
    sql = re.sub(r"order by .*", "", text_only(QUERIES[name]))
    aliases = re.findall(r"(?:[\w$#')]|\bend)\s+([a-z_][\w$#]*)(?=\s*,|\s*\n\s*from\b)", sql)
    assert not {alias for alias in aliases if alias in RESERVED}


@pytest.mark.parametrize("name", QUERIES)
def test_no_licensed_views(name):
    assert not re.search(r"active_session_history|dba_hist|dba_addm|dba_advisor", QUERIES[name], re.I)


@pytest.mark.parametrize("name", QUERIES)
def test_brackets_and_binds(name):
    sql = text_only(QUERIES[name])
    assert sql.count("(") == sql.count(")")
    assert all(bind.startswith("b_") for bind in re.findall(r":(\w+)", sql))


def select_list(sql):
    """Các cột của câu select ngoài cùng, đã bỏ hết phần trong ngoặc."""
    while "(" in sql:
        sql = re.sub(r"\([^()]*\)", " ", sql)
    return [re.split(r"\sfrom\s", branch)[0].split(",") for branch in re.split(r"\sunion all\s", sql)]


@pytest.mark.parametrize("name", QUERIES)
def test_union_branches_have_the_same_columns(name):
    lengths = {len(columns) for columns in select_list(text_only(QUERIES[name]))}
    assert len(lengths) == 1


# --- Phiên nào bị coi là chờ khóa

WAITS = [
    # sid, loại phiên, đang chờ gì, loại chờ, bị phiên nào chặn, ở instance nào
    (10, "USER", "enq: TX - row lock contention", "Application", 20, 1),
    (11, "USER", "library cache lock", "Concurrency", 10, 1),
    (12, "USER", "enq: TM - contention", "Application", 21, 2),
    (13, "BACKGROUND", "enq: CF - contention", "Other", 22, 1),
    (20, "USER", "SQL*Net message from client", "Idle", None, None),
    (21, "USER", "SQL*Net message from client", "Idle", None, None),
    (22, "USER", "SQL*Net message from client", "Idle", None, None),
    (30, "USER", "PX Deq: Execute Reply", "Idle", 31, 1),               # truy vấn song song chờ tiến trình con của nó
    (31, "USER", "db file sequential read", "User I/O", None, None),
    (32, "USER", "PX Deq: Slave Session Stats", "Other", 31, 1),
    (33, "USER", "PX Deq Credit: send blkd", "Other", 31, 1),
    (40, "USER", "log file sync", "Commit", 3, 1),
    (41, "USER", "read by other session", "User I/O", 31, 1),
    (3, "BACKGROUND", "rdbms ipc message", "Idle", None, None),
    (50, "USER", None, None, None, None),
]


@pytest.fixture
def sessions():
    """Chạy thật các câu truy vấn trên SQLite, với V$SESSION đủ cột như tài liệu; SQLite không cho tên có dấu #."""
    database = sqlite3.connect(":memory:")
    database.row_factory = sqlite3.Row
    database.create_function("sys_context", 2, lambda *_: "1")
    database.create_function("to_number", 1, int)
    for view in ("v$session", "v$process", "v$sess_io", "dba_objects"):
        database.execute(f"create table {view} ({', '.join(name.replace('#', '_no') for name in VIEWS[view])})")
    database.executemany(
        "insert into v$session (sid, type, event, wait_class, blocking_session, blocking_instance) values (?, ?, ?, ?, ?, ?)", WAITS)
    yield lambda sql: database.execute(sql.replace("#", "_no")).fetchall()
    database.close()


def test_only_real_locks_are_counted(sessions):
    counts, = sessions(monitor.SESSION_COUNTS)
    assert (counts["total"], counts["users"], counts["blocked"]) == (len(WAITS), 13, 3)      # không tính tiến trình nền


def test_blocker_is_shown_only_for_real_locks(sessions):
    found = {row["sid"]: (row["blocker"], row["blocker_instance"]) for row in sessions(monitor.SESSIONS)}
    assert found.keys() == {row[0] for row in WAITS}
    assert {sid: blocker for sid, blocker in found.items() if blocker != (None, None)} == {
        10: (20, None), 11: (10, None), 12: (21, 2), 13: (22, None)}


def test_lock_tree_has_only_real_locks(sessions):
    """Phiên gây ra cũng phải có mặt, trừ khi nó ở instance khác."""
    rows = {row["sid"]: row["blocker"] for row in sessions(monitor.BLOCKING)}
    assert rows == {10: 20, 11: 10, 12: 21, 13: 22, 20: None, 22: None}
