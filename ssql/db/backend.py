"""Lớp kết nối. Phần còn lại của ứng dụng chỉ dùng Backend và Connection ở đây,
nên muốn thêm cách kết nối khác (ví dụ JDBC) chỉ cần viết một Backend mới."""

from __future__ import annotations

import locale
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from .. import system
from ..core.errors import error_code
from ..core.tns import with_network_options


class DbError(Exception):
    """Lỗi database, đã tách khỏi loại ngoại lệ riêng của driver."""

    def __init__(self, message: str, offset: int | None = None) -> None:
        super().__init__(message)
        self.offset = offset    # vị trí lỗi trong câu SQL (đếm theo byte), nếu Oracle có báo
        self.output: list[str] = []     # những gì khối PL/SQL đã in ra trước khi lỗi

    @property
    def code(self) -> str:
        return error_code(str(self))


class RestartNeeded(DbError):
    """Muốn đổi sang chế độ thick phải mở lại ứng dụng."""


@dataclass(frozen=True)
class ConnectSpec:
    user: str
    password: str
    descriptor: str
    role: str = ""
    driver: str = "auto"


class Connection(Protocol):
    """Những gì ứng dụng cần ở một kết nối."""

    username: str
    version: str
    driver: str

    def cursor(self) -> Any: ...
    def new_var(self, cursor: Any, type_name: str, size: int = 0) -> Any: ...
    def array_var(self, cursor: Any, count: int) -> Any: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def cancel(self) -> None: ...
    def close(self) -> None: ...
    def in_transaction(self) -> bool: ...
    def convert_error(self, error: Exception) -> Exception: ...


class Backend(Protocol):
    def connect(self, spec: ConnectSpec) -> Connection: ...


# Lỗi cho biết chế độ thin không dùng được với máy chủ này, còn thick thì có thể.
NEEDS_THICK = {"DPY-3010", "DPY-3015", "DPY-3001"}
CONNECT_TIMEOUT = 20    # giây
KEEP_ALIVE = 2          # phút; để VPN/tường lửa không cắt kết nối khi rảnh

# Cỡ biến chuỗi, tính bằng ký tự. Instant Client nhân 4 để ra số byte và khi quá 32767
# thì đổi biến sang CLOB, lúc đó dbms_output.get_lines không nhận. 8191 * 4 = 32764.
TEXT_SIZE = 8191


def readable(cursor: Any, column: Any) -> Any:
    """Biến để đọc một cột chữ: byte hỏng thì hiện � ở đúng chỗ đó, thay vì mất cả kết quả.

    Oracle cắt vài cột V$ theo byte (SQL_TEXT của V$OPEN_CURSOR dài 60 byte), có khi trúng giữa một chữ có dấu.
    None là để driver đọc như thường lệ: các kiểu khác, và chuỗi dài hơn cỡ của một biến VARCHAR2.
    """
    import oracledb

    kind, size = column.type_code, column.display_size or 0
    fits = kind in (oracledb.DB_TYPE_VARCHAR, oracledb.DB_TYPE_CHAR) and size <= TEXT_SIZE
    if fits or kind is oracledb.DB_TYPE_LONG:
        return cursor.var(kind, size, arraysize=cursor.arraysize, encoding_errors="replace")
    return None


class OracleBackend:
    """python-oracledb: chế độ thin, hoặc thick khi máy có Oracle Instant Client."""

    def __init__(self, instant_client: str = "", work_dir: Path | None = None) -> None:
        self.instant_client = instant_client
        self.work_dir = work_dir    # nơi Instant Client ghi nhật ký

    def connect(self, spec: ConnectSpec) -> "OracleConnection":
        import oracledb

        oracledb.defaults.fetch_lobs = False
        oracledb.defaults.fetch_decimals = True
        # Đã có Instant Client thì dùng luôn: nó nối được mọi database mà thin nối được,
        # và không phải mở lại ứng dụng khi đổi qua lại giữa database mới và cũ.
        if spec.driver == "thick" or (spec.driver == "auto" and self.instant_client):
            self._enable_thick()
        return self._open(spec)

    def _open(self, spec: ConnectSpec) -> "OracleConnection":
        import oracledb

        mode = {
            "SYSDBA": oracledb.AUTH_MODE_SYSDBA, "SYSOPER": oracledb.AUTH_MODE_SYSOPER,
        }.get(spec.role, oracledb.AUTH_MODE_DEFAULT)
        try:
            raw = oracledb.connect(
                user=spec.user, password=spec.password, mode=mode, program="sSQL",
                dsn=with_network_options(spec.descriptor, connect_timeout=CONNECT_TIMEOUT, keep_alive=KEEP_ALIVE),
            )
        except oracledb.Error as error:
            raise convert_oracle_error(error) from error
        raw.autocommit = False
        raw.outputtypehandler = readable
        raw.module = "sSQL"     # qua Instant Client thì tham số program bị bỏ qua, V$SESSION chỉ ghi "python@tên máy"
        return OracleConnection(raw)

    def _enable_thick(self) -> None:
        import oracledb

        if not oracledb.is_thin_mode():
            return
        if not self.instant_client:
            raise DbError("Chưa có Oracle Instant Client.")
        try:
            oracledb.init_oracle_client(
                # Trên Linux thư viện được tìm qua LD_LIBRARY_PATH mà __main__ đặt trước khi chạy.
                lib_dir=self.instant_client if system.WINDOWS else None,
                config_dir=client_settings(self.instant_client, self.work_dir) if self.work_dir else None,
            )
        except oracledb.Error as error:
            converted = convert_oracle_error(error)
            if converted.code in ("DPY-2019", "DPI-1047"):
                raise RestartNeeded(str(converted)) from error
            raise converted from error


def convert_oracle_error(error: Exception) -> DbError:
    detail = error.args[0] if error.args else error
    offset = getattr(detail, "offset", None)
    message = getattr(detail, "message", None) or str(error)
    message = re.sub(r"\nHelp: https://\S+", "", message).strip()
    # Driver xếp ORA-00031 vào nhóm mất kết nối, nhưng đó chỉ là câu trả lời của ALTER SYSTEM KILL SESSION:
    # phiên kia đang hoàn tác dở, sẽ bị ngắt sau.
    message = re.sub(r"^DPY-4011: .*\n(?=ORA-00031:)", "", message)
    return DbError(message, offset if isinstance(offset, int) and offset > 0 else None)


class OracleConnection:
    def __init__(self, raw: Any) -> None:
        self._raw = raw
        self.username = (raw.username or "").strip('"').upper()
        self.version = raw.version
        self.driver = "thin" if raw.thin else "thick"

    def cursor(self) -> Any:
        return self._raw.cursor()

    def new_var(self, cursor: Any, type_name: str, size: int = 0) -> Any:
        import oracledb

        types = {
            "VARCHAR2": oracledb.DB_TYPE_VARCHAR, "NUMBER": Decimal,    # DB_TYPE_NUMBER trả float, mất chữ số
            "DATE": oracledb.DB_TYPE_DATE, "CLOB": oracledb.DB_TYPE_CLOB,
            "CURSOR": oracledb.DB_TYPE_CURSOR,
        }
        if type_name == "VARCHAR2":
            # Giá trị dài hơn thì driver tự nới.
            return cursor.var(types[type_name], size or TEXT_SIZE, encoding_errors="replace")
        return cursor.var(types[type_name])

    def array_var(self, cursor: Any, count: int) -> Any:
        import oracledb

        kind = oracledb.DB_TYPE_VARCHAR
        try:    # chính là việc arrayvar làm, nhưng arrayvar không cho chọn cách đọc byte hỏng
            return cursor._impl.create_var(
                cursor.connection, kind, size=TEXT_SIZE, num_elements=count, is_array=True, encoding_errors="replace")
        except (AttributeError, TypeError):     # bản driver khác tổ chức bên trong khác
            return cursor.arrayvar(kind, count, TEXT_SIZE)

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()

    def cancel(self) -> None:
        self._raw.cancel()

    def close(self) -> None:
        self._raw.close()

    def in_transaction(self) -> bool:
        return bool(self._raw.transaction_in_progress)

    def convert_error(self, error: Exception) -> Exception:
        import oracledb

        if isinstance(error, UnicodeDecodeError):       # tên cột thì driver không cho chọn cách đọc; Oracle 19 không cắt tên 184 byte
            return DbError(
                "Có chữ bị cắt giữa ký tự nên không đọc được.\nNếu câu SELECT có biểu thức dài chứa chữ tiếng Việt "
                f"thì hãy đặt tên cho cột đó, ví dụ: AS ghi_chu.\n{error}")
        if isinstance(error, ValueError) and str(error).startswith("year "):    # Oracle có cả ngày trước Công nguyên, Python thì không
            return DbError(
                "Kết quả có ngày nằm ngoài khoảng năm 1 đến 9999 nên không đọc được.\n"
                f"Hãy đổi cột đó sang chữ, ví dụ: to_char(ngay, 'DD/MM/SYYYY').\n{error}")
        return convert_oracle_error(error) if isinstance(error, oracledb.Error) else error


# --- Oracle Instant Client -------------------------------------------------

def check_instant_client(folder: str) -> str:
    """Chuỗi rỗng nếu thư mục dùng được, ngược lại là lý do."""
    path, library = Path(folder).expanduser(), system.client_library()
    if not path.is_dir():
        return "Thư mục không tồn tại."
    if not (found := list(path.glob(f"{library}*"))):
        return f"Không thấy {library}. Hãy chọn thư mục instantclient_19_xx đã giải nén."
    if system.WINDOWS and not _is_64_bit(found[0]):
        return "Đây là bản 32-bit. Hãy tải bản Windows x64."
    return ""


def _is_64_bit(library: Path) -> bool:
    """Đọc loại máy ghi trong phần đầu của file DLL."""
    with open(library, "rb") as stream:
        head = stream.read(4096)
    header = int.from_bytes(head[0x3C:0x40], "little")
    return head[header : header + 6] == b"PE\0\0\x64\x86"


def client_settings(folder: str, work_dir: Path) -> str | None:
    """Thư mục có sqlnet.ora cho Instant Client; None nếu máy đã có cấu hình Oracle riêng.

    Không có file này thì mỗi lần kết nối lỗi, client ghi nhật ký vào thư mục oradiag_<user> trong thư mục nhà.
    """
    client = Path(folder).expanduser()
    # Trên Windows, oci.dll của bản Oracle Client đầy đủ nằm trong bin, còn network nằm cạnh bin.
    if os.environ.get("TNS_ADMIN") or any((home / "network" / "admin" / "sqlnet.ora").exists() for home in (client, client.parent)):
        return None
    work_dir.mkdir(parents=True, exist_ok=True)
    # Client đọc file này theo bảng mã của máy. getencoding() (từ Python 3.11) cho biết đúng bảng mã đó cả khi Python đang ở chế độ UTF-8.
    encoding = locale.getencoding() if hasattr(locale, "getencoding") else locale.getpreferredencoding(False)
    (work_dir / "sqlnet.ora").write_text(f"DIAG_ADR_ENABLED = OFF\nLOG_DIRECTORY_CLIENT = {work_dir}\n", encoding, errors="replace")
    return str(work_dir)


def client_library_path(folder: str, shim: Path) -> str:
    """Giá trị LD_LIBRARY_PATH để nạp Instant Client.

    Ubuntu mới đặt tên thư viện là libaio.so.1t64 trong khi Instant Client tìm
    libaio.so.1, nên tạo một liên kết trong thư mục riêng của ứng dụng.
    """
    folders = [str(Path(folder).expanduser())]
    library = Path("/usr/lib/x86_64-linux-gnu")
    if not (library / "libaio.so.1").exists() and (library / "libaio.so.1t64").exists():
        shim.mkdir(parents=True, exist_ok=True)
        link = shim / "libaio.so.1"
        if not link.is_symlink():
            link.symlink_to(library / "libaio.so.1t64")
        folders.append(str(shim))
    return ":".join(folders)
