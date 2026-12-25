"""Khởi động thật bằng một tiến trình riêng, và phần báo lỗi của chính ứng dụng."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import discard
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget
from ssql import config
from ssql.ui.trouble import Reporter

START = """
import sys
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
from ssql import __main__
from ssql.ui import trouble
from ssql.ui.login import LoginDialog
from ssql.ui.main import MainWindow
LoginDialog.exec = lambda dialog: print("đăng nhập") or 0
trouble.ask = lambda box: print("báo:", box.informativeText().splitlines()[-1]) or True

def look():
    window, = [w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow)]
    print("tab:", [w.title for w in window.windows()], window.isVisible())
    QTimer.singleShot(0, lambda: 1 / 0)
    QTimer.singleShot(0, lambda: 1 / 0)
    QTimer.singleShot(200, lambda: print("còn chạy") or window.close())

QTimer.singleShot(0, lambda: None) if QApplication.instance() else None
real = MainWindow.show
MainWindow.show = lambda self: real(self) or QTimer.singleShot(300, look)
sys.argv = ["ssql", *sys.argv[1:]]
sys.exit(__main__.main())
"""


def run(*arguments, **extra):
    environment = os.environ | {"QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"} | extra
    return subprocess.run([sys.executable, *arguments], capture_output=True, encoding="utf-8", timeout=60, env=environment,
                          cwd=Path(__file__).parent.parent)


def test_version_needs_no_screen():
    result = run("-m", "ssql", "--version", QT_QPA_PLATFORM="khong_co")
    assert result.returncode == 0 and result.stdout.startswith("sSQL ")


def test_start_with_files_and_survive_an_error(tmp_path):
    path = tmp_path / "báo cáo.sql"
    path.write_text("select 1 from dual;", "utf-8")
    result = run("-c", START, str(path), "/khong/co.sql")
    lines = result.stdout.splitlines()
    assert "đăng nhập" in lines and "tab: ['báo cáo.sql'] True" in lines, result.stderr[-2000:]
    assert [line for line in lines if line.startswith("báo:")] == ["báo: ZeroDivisionError: division by zero"]
    assert lines[-1] == "còn chạy" and result.returncode == 0
    log = (config.data_dir() / "loi.log").read_text("utf-8")
    assert log.count("ZeroDivisionError: division by zero") == 2 and "sSQL" in log


def test_start_with_broken_settings_and_drafts():
    for folder, name in ((config.config_dir(), "config.json"), (config.data_dir(), "nhap-1.json"), (config.config_dir(), "window.ini")):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"\x00\xff{h\xe1\xbb\x8fng")
    result = run("-c", START)
    assert "tab: [] True" in result.stdout and "còn chạy" in result.stdout, result.stderr[-2000:]


@pytest.mark.skipif(sys.platform == "win32", reason="chỉ có trên Linux")
def test_restart_with_instant_client(tmp_path):
    """Instant Client chỉ được tìm qua biến môi trường đặt trước, nên ứng dụng tự chạy lại đúng một lần."""
    from ssql.db.backend import client_library_path

    folder = config.data_dir() / "instantclient_19_31"
    folder.mkdir(parents=True)
    script = ("import os, sys\nfrom ssql import __main__, config\nfrom ssql.db import backend\nbackend.check_instant_client = lambda f: ''\n"
              "os.execv = lambda *a: print('chạy lại', a[1][1:], os.environ['LD_LIBRARY_PATH'])\n"
              "config.instant_client = lambda s: sys.argv[1]\n"
              "__main__._use_instant_client(config.Settings())\n__main__._use_instant_client(config.Settings())\n")
    result = run("-c", script, str(folder), LD_LIBRARY_PATH="/cu")
    lines = result.stdout.splitlines()
    assert len(lines) == 1 and lines[0].startswith("chạy lại ['-m', 'ssql', "), result.stderr
    assert lines[0].endswith(f"{client_library_path(str(folder), config.data_dir() / 'lib')}:/cu")


# --- Báo lỗi

@pytest.fixture
def reporter(app, tmp_path, monkeypatch):
    parent = QWidget()
    made = Reporter(parent, tmp_path / "ghi" / "loi.log")
    (tmp_path / "ghi").mkdir()
    made.shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: made.shown.append(box.informativeText()) or 0)
    yield made
    discard(parent)


def throw(reporter, error):
    try:
        raise error
    except BaseException as caught:
        reporter.caught(type(caught), caught, caught.__traceback__)


def test_each_error_is_shown_once_but_always_logged(reporter, app, tmp_path):
    for _ in range(3):
        throw(reporter, ValueError("một"))
        app.processEvents()
    throw(reporter, KeyError("hai"))
    app.processEvents()
    assert len(reporter.shown) == 2 and "ValueError: một" in reporter.shown[0] and "hai" in reporter.shown[1]
    log = (tmp_path / "ghi" / "loi.log").read_text("utf-8")
    assert log.count("ValueError: một") == 3 and "test_start.py" in log


def test_a_storm_of_errors_opens_one_box(reporter, app, monkeypatch):
    def nested(box):
        reporter.shown.append(box.informativeText())
        throw(reporter, KeyError("trong lúc hộp thoại đang mở"))
        app.processEvents()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", nested)
    for number in range(20):
        throw(reporter, ValueError(number))
    app.processEvents()
    assert len(reporter.shown) == 1
    throw(reporter, ValueError("sau đó"))
    app.processEvents()
    assert len(reporter.shown) == 2


def test_copy_details(reporter, app, monkeypatch):
    def press(box):
        next(button for button in box.buttons() if button.text() == "Sao chép chi tiết").click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", press)
    throw(reporter, ValueError("chi tiết"))
    app.processEvents()
    assert QApplication.clipboard().text().startswith("Traceback") and "ValueError: chi tiết" in QApplication.clipboard().text()


def test_log_that_cannot_be_written(app, tmp_path, reporter):
    reporter._log = tmp_path / "ghi"       # là thư mục
    throw(reporter, ValueError("x"))
    app.processEvents()
    assert len(reporter.shown) == 1
