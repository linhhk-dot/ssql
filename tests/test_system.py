"""Những chỗ Windows và Linux làm khác nhau. Trên Linux thì phần Windows chạy với msvcrt và winreg giả."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import client_folder
from ssql import config, system
from ssql.core import tns
from ssql.db import backend

ROOT = Path(__file__).parent.parent


def fake_msvcrt():
    """Khóa theo cách của Windows: đang có người giữ thì báo PermissionError."""
    import fcntl

    def locking(handle, mode, _count):
        try:
            fcntl.flock(handle, fcntl.LOCK_UN if mode == 0 else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PermissionError(13, "Permission denied") from None

    return SimpleNamespace(locking=locking, LK_UNLCK=0, LK_NBLCK=2)


@pytest.fixture
def windows(monkeypatch):
    if sys.platform != "win32":
        monkeypatch.setattr(system, "WINDOWS", True)
        monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt())


@pytest.fixture(params=["windows", "linux"])
def everywhere(request, monkeypatch):
    """Chạy một lần theo cách của Windows, một lần theo cách của Linux (trên máy Windows thì chỉ có lần đầu)."""
    if request.param == "windows":
        request.getfixturevalue("windows")
    elif sys.platform == "win32":
        pytest.skip("chỉ có trên Linux")
    else:
        monkeypatch.setattr(system, "WINDOWS", False)
    return request.param


# --- Thư mục

@pytest.mark.parametrize("on_windows, wanted", [(True, ("AppData/Roaming", "AppData/Local")), (False, (".config", ".local/share"))])
def test_folders(monkeypatch, tmp_path, on_windows, wanted):
    monkeypatch.setattr(system, "WINDOWS", on_windows)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "nhà của tôi")
    names = ("APPDATA", "LOCALAPPDATA") if on_windows else ("XDG_CONFIG_HOME", "XDG_DATA_HOME")
    assert (config.config_dir(), config.data_dir()) == (tmp_path / "config" / "ssql", tmp_path / "data" / "ssql")
    for name in names:
        monkeypatch.delenv(name)
    assert (config.config_dir(), config.data_dir()) == tuple(tmp_path / "nhà của tôi" / folder / "ssql" for folder in wanted)
    shown = system.short_path(config.config_dir())
    assert shown == (str(config.config_dir()) if on_windows else str(Path("~/.config/ssql")))


# --- File

def test_lock_is_held_until_released(everywhere, tmp_path):
    first = system.lock(tmp_path / "a.lock")
    assert first is not None and system.lock(tmp_path / "a.lock") is None and system.lock(tmp_path / "a.lock", wait=.05) is None
    other = system.lock(tmp_path / "b.lock")
    system.unlock(first)
    again = system.lock(tmp_path / "a.lock")
    assert None not in (again, other)
    system.unlock(again), system.unlock(other)


def test_waiting_for_a_lock(everywhere, tmp_path):
    import threading

    held = system.lock(tmp_path / "a.lock")
    timer = threading.Timer(.1, system.unlock, [held])
    timer.start()
    second = system.lock(tmp_path / "a.lock", wait=10)
    timer.join()
    assert second is not None
    system.unlock(second)


@pytest.mark.skipif(sys.platform == "win32", reason="cần fcntl")
def test_disk_without_locks(monkeypatch, tmp_path):
    """Ổ đĩa mạng không có khóa file: vẫn phải mở được ứng dụng, không quay vòng tìm mãi một ngăn trống."""
    import fcntl

    monkeypatch.setattr(system, "WINDOWS", False)
    for error in (OSError(95, "Operation not supported"), PermissionError(13, "Permission denied")):
        def refuse(*_, error=error):
            raise error

        monkeypatch.setattr(fcntl, "flock", refuse)
        handle = system.lock(tmp_path / "a.lock")
        assert handle is not None
        system.unlock(handle)


def test_whole_file_or_the_old_one(everywhere, monkeypatch, tmp_path):
    path = tmp_path / "a.json"
    system.write_file(path, "một\nhai\ud800")
    assert path.read_text("utf-8") == "một\nhai?" and os.listdir(tmp_path) == ["a.json"]
    assert sys.platform == "win32" or path.stat().st_mode & 0o077 == 0      # có thể chứa dữ liệu công ty

    def refuse(self, target):
        raise PermissionError(13, "đang bị giữ")

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr(system, "_PATIENCE", .05)
    with pytest.raises(PermissionError):
        system.write_file(path, "ba")
    assert path.read_text("utf-8") == "một\nhai?" and os.listdir(tmp_path) == ["a.json"]


def test_busy_file_is_tried_again_on_windows(everywhere, monkeypatch, tmp_path):
    """Windows không cho đè lên file trong lúc phần mềm diệt virus đang đọc nó."""
    real, tries = Path.replace, []

    def busy(self, target):
        tries.append(target)
        if len(tries) < 3:
            raise PermissionError(13, "đang bị giữ")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", busy)
    path = tmp_path / "a.json"
    if everywhere == "windows":
        system.write_file(path, "mới")
        assert path.read_text("utf-8") == "mới" and len(tries) == 3
    else:
        with pytest.raises(PermissionError):
            system.write_file(path, "mới")
        assert len(tries) == 1


# --- Chạy lại

@pytest.mark.parametrize("frozen, wanted", [(False, ["-m", "ssql", "a b.sql"]), (True, ["a b.sql"])])
def test_restart(everywhere, monkeypatch, frozen, wanted):
    started = []
    monkeypatch.setattr(system, "FROZEN", frozen)
    monkeypatch.setattr(os, "execv", lambda program, command: started.append((command, {})))
    monkeypatch.setattr(subprocess, "Popen", lambda command, env: started.append((command, env)))
    system.restart("a b.sql")
    (command, environment), = started
    assert command == [sys.executable, *wanted]
    assert environment.get("PYINSTALLER_RESET_ENVIRONMENT") == ("1" if everywhere == "windows" else None)
    assert everywhere == "linux" or environment.items() >= {("PATH", os.environ["PATH"])}


# --- Khóa hệ thống

def test_password_store(everywhere, monkeypatch):
    import keyring
    from keyring.backends.Windows import WinVaultKeyring

    chosen = [object()]
    monkeypatch.setattr(keyring, "get_keyring", lambda: chosen[-1])
    monkeypatch.setattr(keyring, "set_keyring", chosen.append)
    assert system.password_store() is keyring and system.password_store() is keyring
    assert [type(item) for item in chosen[1:]] == ([WinVaultKeyring] if everywhere == "windows" else [])
    assert ("Windows" in system.password_store_name()) == (everywhere == "windows")


# --- Oracle client

def test_instant_client_for_windows(windows, monkeypatch, tmp_path):
    assert "oci.dll" in backend.check_instant_client(str(tmp_path))
    assert "32-bit" in backend.check_instant_client(client_folder(tmp_path / "x86", 0x14C))
    (tmp_path / "hong").mkdir()
    (tmp_path / "hong" / "oci.dll").write_bytes(b"MZ")
    assert "32-bit" in backend.check_instant_client(str(tmp_path / "hong"))
    folder = client_folder(config.data_dir() / "instantclient_19_26")
    assert backend.check_instant_client(folder) == "" and config.instant_client(config.Settings()) == folder


def test_library_is_loaded_from_the_folder_only_on_windows(everywhere, monkeypatch):
    """Trên Linux driver bỏ qua lib_dir, thư viện phải tìm được qua LD_LIBRARY_PATH."""
    import oracledb

    asked = {}
    monkeypatch.setattr(oracledb, "is_thin_mode", lambda: True)
    monkeypatch.setattr(oracledb, "init_oracle_client", lambda **options: asked.update(options))
    backend.OracleBackend("C:/oracle/instantclient_19_26")._enable_thick()
    assert asked == {"lib_dir": "C:/oracle/instantclient_19_26" if everywhere == "windows" else None, "config_dir": None}


def test_settings_of_a_full_client_are_kept(monkeypatch, tmp_path):
    """Bản Oracle Client đầy đủ có oci.dll trong bin, còn sqlnet.ora ở network\\admin bên cạnh."""
    monkeypatch.delenv("TNS_ADMIN", raising=False)
    (tmp_path / "network" / "admin").mkdir(parents=True)
    assert backend.client_settings(str(tmp_path / "bin"), tmp_path / "rieng")
    (tmp_path / "network" / "admin" / "sqlnet.ora").touch()
    assert backend.client_settings(str(tmp_path / "bin"), tmp_path / "rieng") is None


class Registry:
    """Phần của winreg mà ứng dụng dùng, đọc từ một cây dict."""
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, tree):
        self.tree = tree

    def OpenKey(self, key, name):
        from contextlib import nullcontext

        tree = self.tree if key == "HKLM" else key
        if name not in tree:
            raise FileNotFoundError(2, name)
        return nullcontext(tree[name])

    @staticmethod
    def EnumKey(key, index):
        names = [name for name, value in key.items() if isinstance(value, dict)]
        if index >= len(names):
            raise OSError(259, "No more data is available")
        return names[index]

    @staticmethod
    def QueryValueEx(key, name):
        if name not in key:
            raise FileNotFoundError(2, name)
        return key[name], 1


def test_names_from_installed_oracle_clients(windows, monkeypatch, tmp_path):
    for name in ("TNS_ADMIN", "ORACLE_HOME"):
        monkeypatch.delenv(name, raising=False)
    homes = [tmp_path / "client 19", tmp_path / "client32"]
    for home in homes:
        (home / "network" / "admin").mkdir(parents=True)
        (home / "network" / "admin" / "tnsnames.ora").touch()
    tree = {r"SOFTWARE\ORACLE": {"inst_loc": "C:/", "ODP.NET": {}, "KEY_OraClient19Home1": {"ORACLE_HOME": str(homes[0])}},
            r"SOFTWARE\WOW6432Node\ORACLE": {"KEY_cu": {"ORACLE_HOME": str(homes[1])}, "KEY_da_go": {"ORACLE_HOME": str(tmp_path / "mat")}}}
    monkeypatch.setitem(sys.modules, "winreg", Registry(tree))
    found = [home / "network" / "admin" / "tnsnames.ora" for home in homes]
    assert tns.candidate_files(tmp_path / "rieng") == found
    monkeypatch.setitem(sys.modules, "winreg", Registry({}))        # máy chưa từng cài Oracle
    assert tns.candidate_files(tmp_path / "rieng") == []


# --- Chữ

def test_text_on_windows():
    """Chữ 9 pt của Windows được nâng lên bằng cỡ chữ của giao diện; ô soạn thảo dùng font có sẵn của Windows."""
    script = """
from ssql import system
system.WINDOWS = True
from PyQt6.QtGui import QFontDatabase
from PyQt6.QtWidgets import QApplication
from ssql.ui import theme

class App(QApplication):
    def __init__(self, arguments):
        super().__init__(arguments)
        self.before = self.font().pointSizeF()

theme.QApplication = App
app = theme.start([])
theme.apply(app, "dark")
QFontDatabase.families = staticmethod(lambda: ["Arial", "Consolas"])
print(round(9 * app.font().pointSizeF() / app.before, 1), theme.current().name, theme.monospace(11).family())
"""
    environment = os.environ | {"QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, encoding="utf-8", timeout=60, env=environment, cwd=ROOT)
    assert result.stdout.split() == ["10.5", "dark", "Consolas"], result.stderr[-1500:]
