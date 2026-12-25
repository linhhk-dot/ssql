"""Lỗi chưa lường tới trong chính ứng dụng: ghi lại, báo cho người dùng rồi chạy tiếp.

Một hàm xử lý sự kiện ném lỗi thì PyQt gọi sys.excepthook; với hook mặc định, cả tiến trình dừng ngay tại
chỗ và mất những gì đang soạn.
"""

from __future__ import annotations

import faulthandler
import sys
import traceback
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

from .. import APP_NAME, __version__
from . import icons
from .dialogs import ask, message_box

_MOST = 1_000_000   # byte; lớn hơn thì bắt đầu lại file ghi lỗi


class Reporter(QObject):
    def __init__(self, window: QWidget, log: Path) -> None:
        super().__init__(window)
        self._window, self._log = window, log
        self._told: set[str] = set()    # lỗi đã báo; lỗi lặp lại mỗi lần vẽ thì chỉ hỏi một lần
        self._waiting = ""              # lỗi sắp báo hoặc đang báo
        self._soon = QTimer(self, interval=0, singleShot=True)      # có thể đang ở giữa một lần vẽ
        self._soon.timeout.connect(self._tell)
        self._native = None             # giữ file mở cho faulthandler

    def install(self) -> None:
        with suppress(OSError):     # trên Windows không xóa được khi một cửa sổ sSQL khác đang mở file này
            if self._log.stat().st_size > _MOST:
                self._log.unlink()
        with suppress(OSError):
            self._log.parent.mkdir(parents=True, exist_ok=True)
            self._native = open(self._log, "a", encoding="utf-8")
            faulthandler.enable(self._native)       # sập trong thư viện C (Qt, Instant Client) cũng còn dấu vết
        sys.excepthook = self.caught

    def caught(self, kind, error, trace) -> None:
        if issubclass(kind, KeyboardInterrupt):     # Ctrl+C ở terminal
            QApplication.quit()
            return
        text = "".join(traceback.format_exception(kind, error, trace))
        with suppress(Exception):
            sys.stderr.write(text)
        with suppress(OSError), open(self._log, "a", encoding="utf-8", errors="replace") as stream:
            stream.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}  {APP_NAME} {__version__}\n{text}\n")
        if text not in self._told and not self._waiting:
            self._told.add(text)
            self._waiting = text
            self._soon.start()

    def _tell(self) -> None:
        text = self._waiting
        try:
            parent = QApplication.activeModalWidget() or self._window
            box = message_box(
                parent, icons.icon("error", "error"), APP_NAME, f"{APP_NAME} vừa gặp một lỗi của chính nó, nhưng vẫn chạy tiếp được.",
                f"Nội dung đang soạn vẫn còn. Chi tiết được ghi ở {self._log}.\n\n{text.rstrip().splitlines()[-1][:500]}")
            copy = box.addButton("Sao chép chi tiết", QMessageBox.ButtonRole.ActionRole)
            box.setDefaultButton(box.addButton("Đóng", QMessageBox.ButtonRole.AcceptRole))
            ask(box)
            if box.clickedButton() is copy:
                QApplication.clipboard().setText(text)
        finally:
            self._waiting = ""
