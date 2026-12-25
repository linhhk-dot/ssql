"""Mọi chỗ Windows và Linux làm khác nhau. Phần còn lại của ứng dụng gọi các hàm ở đây, không tự hỏi đang chạy trên hệ nào."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from itertools import count
from pathlib import Path

WINDOWS = sys.platform == "win32"
FROZEN = getattr(sys, "frozen", False)      # bản đóng gói bằng PyInstaller, không có python riêng để gọi
_PATIENCE = 2       # giây; phần mềm diệt virus hay giữ file vừa ghi một lúc


def config_base() -> Path:
    return _folder("APPDATA", "AppData/Roaming") if WINDOWS else _folder("XDG_CONFIG_HOME", ".config")


def data_base() -> Path:
    return _folder("LOCALAPPDATA", "AppData/Local") if WINDOWS else _folder("XDG_DATA_HOME", ".local/share")


def _folder(variable: str, fallback: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / fallback)


def short_path(path: Path | str) -> str:
    """Đường dẫn để hiện cho người dùng. Trên Linux thư mục nhà viết gọn thành ~."""
    return str(path) if WINDOWS else str(path).replace(str(Path.home()), "~", 1)


# --- File -------------------------------------------------------------------

def lock(path: Path, wait: float = 0) -> int | None:
    """Khóa một file, chờ tối đa ``wait`` giây. Trả về số hiệu để đưa cho ``unlock``; None là chương trình khác đang giữ."""
    handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    end = time.monotonic() + wait
    while not _try_lock(handle):
        if time.monotonic() >= end:
            os.close(handle)
            return None
        time.sleep(.02)
    return handle


def _try_lock(handle: int) -> bool:
    try:
        if WINDOWS:
            import msvcrt

            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except PermissionError:     # Windows báo "đang có người giữ" bằng lỗi này
        return not WINDOWS
    except OSError:             # ổ đĩa không có khóa file: coi như chỉ có một cửa sổ
        pass
    return True


def unlock(handle: int) -> None:
    if WINDOWS:
        import msvcrt

        with suppress(OSError):     # không nhả trước thì Windows có thể giữ thêm một lúc sau khi đóng
            msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
    os.close(handle)


def write_file(path: Path, text: str) -> None:
    """Ghi trọn file hoặc giữ nguyên file cũ. Chỉ người dùng này đọc được."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")    # mkstemp đặt quyền 0600
    try:
        with open(handle, "w", encoding="utf-8", errors="replace") as stream:
            stream.write(text)
        move(Path(temporary), path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def move(source: Path, target: Path) -> None:
    """Đổi tên, đè lên file cũ. Trên Windows việc này bị từ chối trong lúc có chương trình khác đang đọc file đó."""
    end = time.monotonic() + _PATIENCE
    while True:
        try:
            source.replace(target)
            return
        except PermissionError:
            if not WINDOWS or time.monotonic() >= end:
                raise
        time.sleep(.02)


# --- Tiến trình -------------------------------------------------------------

def restart(*arguments: str) -> None:
    """Chạy lại ứng dụng. Trên Linux hàm này không trả về; trên Windows bản mới đã mở, bản này phải tự thoát."""
    command = [sys.executable, *([] if FROZEN else ["-m", "ssql"]), *arguments]
    if WINDOWS:
        # PyInstaller coi tiến trình con là một phần của bản đang chạy, trừ khi có biến này.
        subprocess.Popen(command, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    else:
        os.execv(command[0], command)


# --- Khóa hệ thống ----------------------------------------------------------

def password_store_name() -> str:
    return "Windows Credential Manager" if WINDOWS else "GNOME Keyring"


def password_store():
    """Thư viện keyring. Bản đóng gói không còn thông tin để nó tự tìm nơi cất, nên trên Windows thì chỉ thẳng."""
    import keyring

    if WINDOWS:
        from keyring.backends.Windows import WinVaultKeyring

        if not isinstance(keyring.get_keyring(), WinVaultKeyring):
            keyring.set_keyring(WinVaultKeyring())
    return keyring


# --- Oracle client ----------------------------------------------------------

def client_library() -> str:
    return "oci.dll" if WINDOWS else "libclntsh.so"


def tns_folders() -> list[Path]:
    """Những nơi trên máy này thường có tnsnames.ora, ngoài TNS_ADMIN và ORACLE_HOME."""
    if WINDOWS:
        return [home / "network" / "admin" for home in _registered_homes()]
    return [Path.home() / ".oracle", Path.home(), Path("/etc")]


def _registered_homes() -> list[Path]:
    """Thư mục của các bản Oracle Client đã cài, kể cả bản 32-bit: tnsnames.ora của nó vẫn dùng được."""
    import winreg

    found = []
    for place in (r"SOFTWARE\ORACLE", r"SOFTWARE\WOW6432Node\ORACLE"):
        with suppress(OSError), winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, place) as oracle:
            for index in count():       # hết mục thì EnumKey báo OSError
                name = winreg.EnumKey(oracle, index)
                with suppress(OSError), winreg.OpenKey(oracle, name) as home:
                    found.append(Path(winreg.QueryValueEx(home, "ORACLE_HOME")[0]))
    return found
