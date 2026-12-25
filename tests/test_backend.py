"""Driver python-oracledb thật, nhưng không có database để kết nối tới."""

import asyncio
import datetime as dt
import socket
import subprocess
import sys
from decimal import Decimal
from types import SimpleNamespace

import pytest

from ssql.core.errors import hint_for, is_connection_lost
from ssql.core.tns import build_descriptor
from ssql.db.backend import (
    ConnectSpec, DbError, OracleBackend, OracleConnection, RestartNeeded, check_instant_client, client_library_path,
    client_settings, convert_oracle_error, readable,
)


def spec(port, **extra):
    return ConnectSpec("apps", "x", build_descriptor("127.0.0.1", port, sid="UAT"), **extra)


def test_unreachable_server_gives_a_hint():
    with socket.socket() as probe:      # cổng vừa đóng: chắc chắn không ai nghe
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with pytest.raises(DbError) as caught:
        OracleBackend().connect(spec(port))
    assert caught.value.code == "DPY-6005" and "VPN" in hint_for(str(caught.value))


def test_thick_without_client_folder():
    with pytest.raises(DbError, match="Instant Client"):
        OracleBackend().connect(spec(1, driver="thick"))


@pytest.mark.parametrize("client, driver, expected", [
    ("", "auto", ["open"]), ("/opt/ic", "auto", ["thick", "open"]),
    ("/opt/ic", "thin", ["open"]), ("/opt/ic", "thick", ["thick", "open"]),
])
def test_driver_choice(monkeypatch, client, driver, expected):
    backend = OracleBackend(client)
    calls = []
    monkeypatch.setattr(backend, "_open", lambda _: calls.append("open"))
    monkeypatch.setattr(backend, "_enable_thick", lambda: calls.append("thick"))
    backend.connect(spec(1, driver=driver))
    assert calls == expected


def test_missing_library_asks_for_restart(tmp_path):
    """Chạy ở tiến trình riêng vì chế độ thick có hiệu lực cho cả tiến trình."""
    script = (
        "from ssql.db.backend import *\n"
        "try:\n    OracleBackend('/khong/co').connect(ConnectSpec('a', 'b', 'c', driver='thick'))\n"
        "except RestartNeeded as e:\n    print('RESTART', e.code)\n"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert done.stdout.strip() == "RESTART DPI-1047", done.stderr


def test_error_offset_and_help_link_removed():
    import oracledb
    from oracledb import errors

    detail = errors._Error("ORA-00942: table or view does not exist\nHelp: https://docs.oracle.com/x", code=942, offset=14)
    converted = convert_oracle_error(oracledb.DatabaseError(detail))
    assert (str(converted), converted.offset) == ("ORA-00942: table or view does not exist", 14)


def driver_error(code, text):
    """Lỗi do chính thư viện oracledb dựng, đúng như khi máy chủ trả về mã này."""
    import oracledb
    from oracledb import errors

    return convert_oracle_error(oracledb.DatabaseError(errors._Error(f"ORA-{code:05}: {text}", code=code)))


def test_marked_for_kill_is_not_a_lost_connection():
    """Driver tự đổi ORA-00031 thành "mất kết nối", trong khi đó là ngắt phiên thành công."""
    error = driver_error(31, "session marked for kill")
    assert str(error) == "ORA-00031: session marked for kill" and not is_connection_lost(str(error))


@pytest.mark.parametrize("code", [28, 1012, 1092, 2396, 3113, 3114, 3135, 12537, 12570])
def test_real_losses_are_recognised(code):
    error = driver_error(code, "x")
    assert is_connection_lost(str(error)) and f"ORA-{code:05}" in str(error)


def test_ordinary_errors_are_not_losses():
    for code in (1, 54, 942, 1013, 1031, 1722, 6550, 20001):
        error = driver_error(code, "x")
        assert not is_connection_lost(str(error)) and error.code == f"ORA-{code:05}"


@pytest.mark.skipif(sys.platform == "win32", reason="chỉ có trên Linux")
def test_instant_client_folder(tmp_path):
    assert check_instant_client(str(tmp_path / "x"))
    assert "libclntsh" in check_instant_client(str(tmp_path))
    (tmp_path / "libclntsh.so.19.1").touch()
    assert check_instant_client(str(tmp_path)) == ""
    path = client_library_path(str(tmp_path), tmp_path / "shim")
    assert path.split(":")[0] == str(tmp_path)


def test_text_variables_stay_varchar2_with_instant_client():
    """Instant Client đổi biến chuỗi quá 32767 byte sang CLOB, và get_lines không nhận CLOB."""
    class Cursor:       # không có phần nội bộ như driver đang dùng: mảng vẫn phải tạo được bằng arrayvar
        def var(self, kind, size=0, **options):
            return size

        def arrayvar(self, kind, count, size=0):
            return size

    raw = SimpleNamespace(username="apps", version="19", thin=False)
    connection = OracleConnection(raw)
    for size in (connection.new_var(Cursor(), "VARCHAR2"), connection.array_var(Cursor(), 100)):
        assert 8000 < size and size * 4 <= 32767


def test_timeouts_travel_inside_the_descriptor(monkeypatch):
    import oracledb

    seen = {}

    def connect(**arguments):
        seen.update(arguments)
        raise oracledb.DatabaseError("ORA-01017: x")

    monkeypatch.setattr(oracledb, "connect", connect)
    with pytest.raises(DbError):
        OracleBackend().connect(spec(1521))
    assert "(EXPIRE_TIME=2)" in seen["dsn"] and "(TRANSPORT_CONNECT_TIMEOUT=20)" in seen["dsn"]
    assert seen["program"] == "sSQL"


def test_client_logs_stay_in_the_app_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("TNS_ADMIN", raising=False)
    work = tmp_path / "oracle"
    assert client_settings(str(tmp_path / "ic"), work) == str(work)
    assert f"LOG_DIRECTORY_CLIENT = {work}" in (work / "sqlnet.ora").read_text()
    own = tmp_path / "ic" / "network" / "admin"     # người dùng tự đặt sqlnet.ora thì không đụng tới
    own.mkdir(parents=True)
    (own / "sqlnet.ora").touch()
    assert client_settings(str(tmp_path / "ic"), work) is None
    monkeypatch.setenv("TNS_ADMIN", "/etc/oracle")
    assert client_settings(str(tmp_path / "khac"), work) is None


def test_returned_numbers_keep_every_digit():
    kinds = []
    cursor = SimpleNamespace(var=lambda kind, size=0: kinds.append(kind))
    OracleConnection(SimpleNamespace(username="apps", version="19", thin=False)).new_var(cursor, "NUMBER")
    assert kinds == [Decimal]


# --- Kết nối thật bọc quanh driver

class Raw:
    """Đối tượng kết nối của driver, chỉ ghi lại đã gọi gì."""

    def __init__(self):
        self.username, self.version, self.thin, self.transaction_in_progress = '"Apps"', "19.24.0.0.0", False, True
        self.calls = []

    def __getattr__(self, name):
        return lambda *a: self.calls.append(name) or name


def test_connection_passes_everything_on():
    raw = Raw()
    connection = OracleConnection(raw)
    assert (connection.username, connection.version, connection.driver) == ("APPS", "19.24.0.0.0", "thick")
    assert connection.cursor() == "cursor" and connection.in_transaction()
    connection.commit(), connection.rollback(), connection.cancel(), connection.close()
    assert raw.calls == ["cursor", "commit", "rollback", "cancel", "close"]


def test_only_driver_errors_are_converted():
    import oracledb

    connection = OracleConnection(Raw())
    problem = ValueError("x")
    assert connection.convert_error(problem) is problem
    converted = connection.convert_error(oracledb.DatabaseError("ORA-00942: table or view does not exist"))
    assert isinstance(converted, DbError) and converted.code == "ORA-00942" and converted.offset is None


@pytest.mark.parametrize("message, kind", [
    ("DPY-2019: python-oracledb thick mode cannot be used", RestartNeeded), ("DPI-1047: Cannot locate a 64-bit Oracle Client library", RestartNeeded),
    ("DPI-1050: Oracle Client library is at version 11.1", DbError),
])
def test_instant_client_that_cannot_be_loaded(monkeypatch, message, kind):
    import oracledb

    def refuse(**options):
        raise oracledb.ProgrammingError(message)

    monkeypatch.setattr(oracledb, "is_thin_mode", lambda: True)
    monkeypatch.setattr(oracledb, "init_oracle_client", refuse)
    with pytest.raises(kind) as caught:
        OracleBackend("/opt/ic").connect(spec(1, driver="thick"))
    assert type(caught.value) is kind and message in str(caught.value)


def test_connection_is_opened_without_autocommit(monkeypatch):
    import oracledb

    given = {}
    monkeypatch.setattr(oracledb, "connect", lambda **options: given.update(options) or Raw())
    connection = OracleBackend().connect(spec(1521, role="SYSDBA"))
    assert connection._raw.autocommit is False and given["program"] == "sSQL" and given["mode"] == oracledb.AUTH_MODE_SYSDBA
    assert connection._raw.module == "sSQL"
    assert given["user"] == "apps" and "(SID=UAT)" in given["dsn"] and "TRANSPORT_CONNECT_TIMEOUT" in given["dsn"]
    assert connection._raw.outputtypehandler is readable        # mọi con trỏ của kết nối này đọc được chữ bị cắt dở


# --- Chữ bị cắt giữa ký tự

def offline(work):
    """Chạy ``work`` với một con trỏ thật của driver, chưa nối tới đâu."""
    import oracledb
    from oracledb import thin_impl

    async def inside():
        raw = oracledb.Connection.__new__(oracledb.Connection)
        raw._impl = thin_impl.ThinConnImpl(oracledb.ConnectParams(host="x", service_name="x")._impl)
        raw._verify_connected = lambda: None
        return work(oracledb.Cursor(raw))

    return asyncio.run(inside())


@pytest.mark.parametrize("kind, size, expected", [
    ("VARCHAR", 60, 60), ("CHAR", 5, 5), ("VARCHAR", 8191, 8191), ("LONG", None, 0),
    ("VARCHAR", None, 4000),        # select null from dual
])
def test_text_columns_tolerate_broken_bytes(kind, size, expected):
    import oracledb

    def work(cursor):
        cursor.arraysize = 250
        return readable(cursor, SimpleNamespace(type_code=getattr(oracledb, f"DB_TYPE_{kind}"), display_size=size))

    made = offline(work)
    assert made._impl.encoding_errors == "replace" and made.type is getattr(oracledb, f"DB_TYPE_{kind}")
    assert (made.num_elements, made.size) == (250, expected)


@pytest.mark.parametrize("kind, size", [("NUMBER", 127), ("DATE", 23), ("CLOB", None), ("RAW", 16), ("NVARCHAR", 60), ("VARCHAR", 8192)])
def test_other_columns_are_left_to_the_driver(kind, size):
    """Kiểu khác vẫn theo fetch_decimals, fetch_lobs; chuỗi quá 32767 byte thì Instant Client cần cách đọc khác."""
    import oracledb

    assert offline(lambda cursor: readable(cursor, SimpleNamespace(type_code=getattr(oracledb, f"DB_TYPE_{kind}"), display_size=size))) is None


def test_returned_text_tolerates_broken_bytes():
    """DBMS_OUTPUT và tham số ra. ``arrayvar`` của driver không có lựa chọn này nên phải dùng phần nội bộ của nó."""
    connection = OracleConnection(SimpleNamespace(username="apps", version="19", thin=False))
    text, lines = offline(lambda cursor: (connection.new_var(cursor, "VARCHAR2"), connection.array_var(cursor, 100)))
    assert text._impl.encoding_errors == lines._impl.encoding_errors == "replace"
    assert lines._impl.is_array and (lines.num_elements, lines.size) == (100, text.size) and lines.type is text.type


def test_dates_that_python_does_not_have_are_explained():
    """to_date(1, 'J') là 01/01/4712 trước Công nguyên, thỉnh thoảng gặp trong EBS."""
    connection = OracleConnection(Raw())
    for year in (-4712, 0, 10000):
        with pytest.raises(ValueError) as caught:
            dt.datetime(year, 1, 1)
        converted = connection.convert_error(caught.value)
        assert isinstance(converted, DbError) and "to_char" in str(converted) and str(year) in str(converted)


def test_text_that_still_cannot_be_read_is_explained():
    with pytest.raises(UnicodeDecodeError) as caught:
        b"TI\xe1\xba".decode()
    converted = OracleConnection(Raw()).convert_error(caught.value)
    assert isinstance(converted, DbError) and "đặt tên cho cột" in str(converted) and "position 2-3" in str(converted)
