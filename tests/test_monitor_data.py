"""Các phép tính trên số liệu giám sát, không cần giao diện."""

import datetime as dt
from decimal import Decimal

import pytest

from fake import FakeDatabase
from ssql.db import monitor
from ssql.db.backend import ConnectSpec, DbError
from ssql.ui.monitor.lists import is_alert_error, recovery_percent
from ssql.ui.monitor.overview import findings, percent_of
from ssql.ui.monitor.sessions import blocking_order

GB = 1024**3


@pytest.fixture
def fake():
    database = FakeDatabase()
    yield database
    assert database.misuse == [] and database.open_cursors == 0


@pytest.fixture
def connection(fake):
    return fake.connect(ConnectSpec("apps", "x", "UAT"))


def test_numbers_become_plain_python(connection, monkeypatch):
    rows = monitor.select(connection, monitor.SESSIONS)
    assert rows[0]["sid"] == 418 and rows[0]["username"] == "APPS"
    assert monitor._plain(Decimal("12")) == 12 and isinstance(monitor._plain(Decimal("12")), int)
    assert monitor._plain(Decimal("1.5")) == 1.5


# --- Tốc độ giữa hai lần đọc

def io_row(name, reads, read_ms, size=0):
    return {"file_name": name, "reads": reads, "writes": 0, "read_bytes": size, "write_bytes": 0, "read_ms": read_ms, "write_ms": 0}


def test_rates_need_two_readings():
    row = monitor.io_rates([io_row("a", 100, 500)], None, 0)[0]
    assert row["reads_rate"] is None and row["read_ms_now"] is None
    assert row["read_ms_all"] == 5


def test_rates():
    old, new = [io_row("a", 100, 500, 1000)], [io_row("a", 300, 900, 5000), io_row("mới", 10, 10)]
    first, second = monitor.io_rates(new, old, 10)
    assert first["reads_rate"] == 20 and first["read_bytes_rate"] == 400
    assert first["read_ms_now"] == 2 and first["read_ms_all"] == 3
    assert first["write_ms_now"] is None        # không ghi lần nào thì không có trung bình
    assert second["reads_rate"] is None         # file vừa thêm


def test_rates_after_a_database_restart():
    row = monitor.io_rates([io_row("a", 5, 5)], [io_row("a", 9000, 9000)], 10)[0]
    assert row["reads_rate"] is None and row["read_ms_now"] is None


def test_io_snapshot(connection):
    first = monitor.io_snapshot(connection)
    second = monitor.io_snapshot(connection)
    for part in ("files", "functions", "waits"):
        assert len(monitor.io_rates(second[part], first[part], 1)) == len(second[part]) > 0


# --- Tablespace

def test_tablespaces(connection):
    rows = {row["name"]: row for row in monitor.tablespaces(connection)}
    data = rows["APPS_TS_TX_DATA"]
    assert data["files"] == 4 and data["used"] + data["free"] == data["bytes"]
    assert data["used_pct"] == pytest.approx(100 * data["used"] / data["bytes"])
    assert 97 < data["most_pct"] < 98 and not data["calm"]
    assert rows["TEMP"]["calm"] and rows["APPS_UNDOTS1"]["calm"]


def test_tablespace_without_files_or_free_space(connection, monkeypatch):
    answers = {
        monitor.TABLESPACES: [{"name": n, "contents": "PERMANENT", "status": "ONLINE", "block_size": 8192, "bigfile": "NO"} for n in ("DAY", "OFF", "OFF2")],
        monitor.FILE_TOTALS: [{"name": "DAY", "files": 1, "bytes": 100, "most": 100}, {"name": "OFF2", "files": 3, "bytes": None, "most": None}],
        monitor.FREE_TOTALS: [], monitor.TEMP_FREE: [],
    }
    monkeypatch.setattr(monitor, "select", lambda _, sql, **__: answers[sql])
    full, offline, unreadable = monitor.tablespaces(connection)
    assert full["used_pct"] == full["most_pct"] == 100 and full["free"] == 0
    assert offline["bytes"] is None and offline["most_pct"] is None and offline["files"] == 0
    assert unreadable["bytes"] is None and unreadable["used_pct"] is None and unreadable["files"] == 3     # file offline: cỡ là NULL


def test_tablespace_files(connection):
    files = monitor.tablespace_files(connection, "APPS_TS_TX_IDX", False)
    assert [row["file_id"] for row in files] == [7, 8, 9]
    assert all(row["used"] + row["free"] == row["bytes"] and row["grows"] == "Có" for row in files)
    assert all(row["most"] == row["maxbytes"] > row["bytes"] for row in files)
    temp = monitor.tablespace_files(connection, "TEMP", True)
    assert temp[0]["used"] is None and temp[0]["used_pct"] is None


@pytest.mark.parametrize("size, limit, grows, most", [
    (866, 0, "NO", 866),        # không tự tăng: Oracle ghi MAXBYTES là 0, không phải là "tối đa 0 B"
    (866, 0, None, 866), (100, 500, "YES", 500),
    (600, 500, "YES", 600),     # đã resize vượt mức tự tăng
    (None, None, None, None), (None, 0, "NO", None),        # file offline
])
def test_largest_size_of_a_file(connection, monkeypatch, size, limit, grows, most):
    file = {"file_id": 7, "bytes": size, "maxbytes": limit, "autoextensible": grows}
    monkeypatch.setattr(monitor, "select", lambda _, sql, **__: [dict(file)] if sql is monitor.DATA_FILES else [])
    found, = monitor.tablespace_files(connection, "A", False)
    assert found["most"] == most and found["maxbytes"] == limit      # hộp thoại Tự tăng cỡ vẫn cần số gốc


def test_disk_groups_without_the_right(fake, connection):
    fake.monitor.denied = {"v$asm_diskgroup_stat"}
    assert monitor.disk_groups(connection) == []


# --- SQL

def test_sql_details(connection):
    assert monitor.sql_details(connection, "7ws837zynp1zv", 0)["executions"] == 1240
    assert monitor.sql_details(connection, "khong_con", 0) is None
    assert monitor.sql_details(connection, None, None) is None


def test_plan_of_an_unknown_child_uses_the_latest(connection):
    assert "child number 0" in monitor.cursor_plan(connection, "7ws837zynp1zv", None)
    assert "child number 3" in monitor.cursor_plan(connection, "7ws837zynp1zv", 3)


def test_top_sql_only_accepts_known_orders(connection):
    assert monitor.top_sql(connection, "cpu", 60)
    with pytest.raises(ValueError):
        monitor.top_sql(connection, "cpu; drop table t", 60)


# --- Tổng quan

def test_overview(connection):
    data = monitor.overview(connection, True)
    assert data["denied"] == [] and data["space"][0]["name"] == "APPS_TS_TX_DATA"
    assert "space" not in monitor.overview(connection, False)


def test_overview_keeps_what_the_user_may_see(fake, connection):
    fake.monitor.denied = {"v$osstat", "dba_tablespace_usage_metrics"}
    data = monitor.overview(connection, True)
    assert data["denied"] == ["host", "space"] and data["host"] == {} and data["counts"]["users"] == 31


def test_overview_in_a_pluggable_database(fake, connection):
    fake.monitor.recovery, fake.monitor._limits = None, lambda _: []
    data = monitor.overview(connection, False)
    assert data["limits"] == [{"name": "processes", "used": 39, "peak": None, "most": "800"}, {"name": "sessions", "used": 39, "peak": None, "most": "1226"}]
    assert data["area"] == monitor.recovery_area(connection) == {"hidden": True} and data["denied"] == []
    fake.monitor.settings = {"processes": "800", "sessions": "1226", "db_recovery_file_dest": None}
    assert monitor.overview(connection, False)["area"] is None and monitor.recovery_area(connection) == {}
    fake.monitor.denied = {"v$parameter", "v$process", "v$session"}
    data = monitor.overview(connection, False)
    assert data["limits"] == [] and data["area"] is None and {"settings", "process_count", "counts"} <= set(data["denied"])


def test_settings_are_only_asked_when_needed(fake, connection):
    monitor.overview(connection, True)
    assert not any("v$parameter" in sql for sql in fake.log)


def test_overview_without_any_right(fake, connection):
    fake.monitor.denied = {"v$sysstat", "v$osstat", "v$session", "v$resource_limit", "v$sgainfo", "v$pgastat", "v$recovery_file_dest",
                           "v$instance", "v$database", "dba_tablespace_usage_metrics"}
    with pytest.raises(DbError, match="ORA-00942"):
        monitor.overview(connection, True)


def test_overview_does_not_hide_other_errors(connection, monkeypatch):
    def broken(*_, **__):
        raise DbError("DPY-4011: the database or network closed the connection")

    monkeypatch.setattr(monitor, "select", broken)
    with pytest.raises(DbError, match="DPY-4011"):
        monitor.overview(connection, False)


def healthy(**changes):
    return {
        "counts": {"blocked": 0}, "area": None, "limits": [{"name": "processes", "used": 100, "peak": 120, "most": "800"}],
        "database": {"open_mode": "READ WRITE"}, "instance": {"parallel": "NO", "instance_name": "UAT"}, "denied": [], **changes,
    }


def test_nothing_to_report():
    assert [item.tone for item in findings(healthy(), [], "APPS")] == ["success"]


def test_findings_put_the_urgent_first():
    space = [{"name": "A", "used_pct": 88.0}, {"name": "B", "used_pct": 99.5}]
    found = findings(healthy(counts={"blocked": 2}), space, "APPS")
    assert [(item.tone, item.page) for item in found] == [("error", "tablespaces"), ("warning", "locks"), ("warning", "tablespaces")]
    assert found[0].about == "B" and "99,5%" in found[0].text


def test_findings_are_cut_short():
    found = findings(healthy(), [{"name": f"T{n}", "used_pct": 90.0} for n in range(12)], "APPS")
    assert len(found) == 5 and "8 mục nữa" in found[-1].text


def test_findings_about_limits_and_recovery_area():
    area = {"space_limit": 100 * GB, "space_used": 97 * GB, "space_reclaimable": 1 * GB}
    limits = [{"name": "sessions", "used": 700, "peak": 1, "most": "800"}, {"name": "processes", "used": 700, "peak": 1, "most": "UNLIMITED"}]
    found = findings(healthy(area=area, limits=limits), [], "APPS")
    assert [item.tone for item in found] == ["error", "warning"]
    assert "96,0%" in found[0].text and "700 / 800" in found[1].text


def test_findings_about_the_database():
    text = " ".join(item.text for item in findings(healthy(
        database={"open_mode": "MOUNTED"}, instance={"parallel": "YES", "instance_name": "UAT1"}, denied=["host"]), [], "APPS"))
    assert "MOUNTED" in text and "RAC" in text and "UAT1" in text and "select_catalog_role" in text


def test_recovery_percent():
    assert recovery_percent(None) is None
    assert recovery_percent({"space_limit": 0, "space_used": 0, "space_reclaimable": 0}) is None
    assert recovery_percent({"space_limit": 200, "space_used": 120, "space_reclaimable": 20}) == 50


def test_percent_of_a_limit():
    assert percent_of({"used": 5, "most": "UNLIMITED"}) is None and percent_of({"used": 5, "most": "0"}) is None
    assert percent_of({"used": 5, "most": "10"}) == 50


# --- Khóa

def session(sid, blocker=None, instance=None):
    return {"sid": sid, "blocker": blocker, "blocker_instance": instance}


def order(*rows):
    return [(row["sid"], parent and parent["sid"]) for row, parent in blocking_order(list(rows))]


def test_blocking_order():
    assert order(session(3, 2), session(2, 1), session(1), session(4, 1)) == [(1, None), (2, 1), (3, 2), (4, 1)]


def test_blocking_circle_is_cut():
    assert order(session(1, 2), session(2, 1)) == [(1, None), (2, 1)]
    assert order(session(7, 7)) == [(7, None)]


def test_blocker_on_another_instance_is_not_mixed_up():
    """SID 1 ở instance khác không phải là SID 1 ở đây."""
    assert order(session(1), session(2, 1, instance=2), session(3, 1)) == [(1, None), (3, 1), (2, None)]


def test_alert_errors():
    line = lambda kind, text: {"message_type": kind, "message": text, "at_time": dt.datetime.now()}
    assert is_alert_error(line(3, "gì đó")) and is_alert_error(line(5, "ORA-00600: internal error"))
    assert not is_alert_error(line(5, "Archived Log entry")) and not is_alert_error(line(1, None))
