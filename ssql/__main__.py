"""Điểm khởi động: python -m ssql [file ...], hoặc sSQL.exe trên Windows."""

from __future__ import annotations

import os
import sys

from . import APP_ID, APP_NAME, __version__, config, system


def _use_instant_client(settings: config.Settings) -> None:
    """Trên Linux, Instant Client chỉ được tìm qua LD_LIBRARY_PATH đặt trước khi tiến trình chạy."""
    from .db.backend import check_instant_client, client_library_path

    folder = config.instant_client(settings)
    if system.WINDOWS or not folder or check_instant_client(folder):
        return
    wanted = client_library_path(folder, config.data_dir() / "lib")
    current = os.environ.get("LD_LIBRARY_PATH", "")
    if current.startswith(wanted) or os.environ.get("SSQL_RESTARTED"):
        return
    os.environ["LD_LIBRARY_PATH"] = f"{wanted}:{current}" if current else wanted
    os.environ["SSQL_RESTARTED"] = "1"
    system.restart(*sys.argv[1:])


def main() -> int:
    if "--version" in sys.argv[1:]:
        print(APP_NAME, __version__)
        return 0
    settings = config.load()
    _use_instant_client(settings)

    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    from .ui import icons, theme
    from .ui.main import MainWindow
    from .ui.trouble import Reporter
    from .ui.workspace import Workspace

    QApplication.setApplicationName(APP_ID)
    QApplication.setDesktopFileName(APP_ID)     # phải đặt trước khi tạo ứng dụng
    app = theme.start(sys.argv)
    app.setApplicationDisplayName(APP_NAME)
    app.setWindowIcon(icons.app_icon())
    theme.follow_system(app)
    theme.apply(app, settings.appearance)
    window = MainWindow(Workspace(settings))
    Reporter(window, config.data_dir() / "loi.log").install()
    window._connection_changed()
    window.show()
    for path in sys.argv[1:]:
        if os.path.isfile(path):
            window.open_path(path)
    QTimer.singleShot(0, window.login)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
