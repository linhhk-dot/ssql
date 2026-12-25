"""Hộp thoại tự kiểm tra: chạy từng mục của ``db.selfcheck`` trên một phiên riêng."""

from __future__ import annotations

import sys
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QCheckBox, QDialog, QHBoxLayout, QPushButton, QWidget

from .. import APP_NAME, __version__
from ..core import units
from ..db import selfcheck
from ..db.selfcheck import DENIED, OK, SKIPPED, WRONG, Check, Outcome
from ..db.session import Session
from .dialogs import page as dialog_page
from .monitor import PAGES, MonitorWindow
from .monitor.base import Page
from .table import Column, DataTable, Row
from .widgets import Banner, label

_MARKS = {OK: ("commit", "success", False), WRONG: ("error", "error", False), DENIED: ("lock", "warning", False), SKIPPED: ("ring", "muted", True)}
_VERDICTS = {WRONG: "Chưa đúng", SKIPPED: "Không thử", DENIED: "Thiếu quyền", OK: "Đúng"}      # xếp theo chữ thì mục đáng xem đứng trước


class _Stage(MonitorWindow):
    """Chỗ đứng cho các trang giám sát trong lúc kiểm tra: không hiện ra, không tự mở phiên."""

    def _open(self) -> None:
        pass


class SelfCheckDialog(QDialog):
    LIMIT = 60      # giây cho mỗi mục; lâu hơn thì dừng mục đó rồi chạy mục sau

    def __init__(self, workspace, parent: QWidget) -> None:
        super().__init__(parent)
        self.resize(1040, 660)
        self.workspace = workspace
        self.running = False
        self.outcomes: list[Outcome] = []
        self._waiting: list[Check] = []
        self._unrun = 0                                 # số mục bị bỏ vì dừng giữa chừng
        self._session: Session | None = None
        self._stage: _Stage | None = None
        self._name = selfcheck.temporary_name()
        self._stopped = self._leaving = self._slow = False
        self._dirty = False                             # đã bắt đầu phần ghi mà chưa dọn xong
        self._limit = QTimer(self, singleShot=True)
        self._limit.timeout.connect(self._too_slow)

        what = label(
            f"{APP_NAME} mở một phiên riêng, chạy thử mọi truy vấn của ứng dụng trên {workspace.profile.title} rồi so kết quả. "
            "Nếu không chọn phần ghi thì chỉ đọc, không sửa gì trên database.", "muted")
        what.setWordWrap(True)
        self._refusal = (
            "Kết nối này là PROD nên không thử phần ghi." if workspace.profile.environment == "PROD" else
            "Kết nối này đặt ở chế độ chỉ đọc nên không thử phần ghi." if workspace.read_only else ""
        )
        self.write = QCheckBox("Thử cả phần ghi: insert, commit, Explain Plan, biên dịch, các lệnh quản trị")
        self.write.setEnabled(not self._refusal)
        detail = label(self._refusal or (
            f"Tạo bảng {self._name}_T, package {self._name}_P và trigger {self._name}_G trong schema {workspace.user}, "
            "xong xóa ngay. Lệnh thêm datafile, đổi cỡ, tạo tablespace, ngắt phiên chỉ gửi với tên không có thật để xem Oracle "
            f"có hiểu không, nên không đổi gì; alert log có thể ghi vài dòng lỗi mang tên {self._name}."), "muted", "small")
        detail.setWordWrap(True)
        detail.setContentsMargins(26, 0, 0, 0)
        self.banner = Banner()
        self.table = DataTable([
            Column("number", "#", "integer"), Column("verdict", "Kết luận"), Column("group", "Nhóm"), Column("name", "Mục"),
            Column("note", "Chi tiết"), Column("time", "Thời gian"),
        ], ("number",), mark=lambda row: _MARKS[row["state"]], name="tu_kiem_tra")
        self.progress = label(tone="muted", kind="small")
        self.copy_button = QPushButton("Sao chép kết quả", autoDefault=False, enabled=False)
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.report()))
        self.start_button = QPushButton("Bắt đầu", default=True)
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(lambda: self.stop() if self.running else self.start())
        close = QPushButton("Đóng", autoDefault=False)
        close.clicked.connect(self.reject)

        box = dialog_page(self, "Tự kiểm tra")
        for widget in (what, self.write, detail, self.banner):
            box.addWidget(widget)
        box.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(self.copy_button)
        row.addWidget(self.progress, 1)
        row.addWidget(self.start_button)
        row.addWidget(close)
        box.addLayout(row)

    def report(self) -> str:
        return selfcheck.report(f"{APP_NAME} {__version__}, tự kiểm tra", self.outcomes, self._unrun)

    def reject(self) -> None:
        if self.running:        # chờ dừng hẳn và xóa xong đối tượng tạm rồi mới đóng
            self._leaving = True
            self.stop()
        else:
            super().reject()

    # Chạy

    def start(self) -> None:
        if not self.workspace.is_connected:
            self.banner.say("Chưa kết nối.", "Đóng hộp thoại này rồi kết nối lại (Ctrl+L).", "warning")
            return
        self.outcomes, self._unrun = [], 0
        self._stopped = self._dirty = False
        self.table.show_rows([])
        self.table.sort_by("number", False)
        self.banner.hide()
        self._stage = _Stage(self.workspace, None)
        self._waiting = [*selfcheck.read_checks(), *(self._page_check(kind(self._stage)) for kind in PAGES)]
        if self.write.isChecked() and not self._refusal:
            self._waiting += selfcheck.write_checks(self._name)
        self._set_running(True)
        self._open()

    def stop(self) -> None:
        """Thôi các mục còn lại; đối tượng tạm thì vẫn phải xóa."""
        self._stopped = True
        self.start_button.setEnabled(False)
        if self._session:
            self._session.cancel()

    def _set_running(self, on: bool) -> None:
        self.running = on
        self.start_button.setEnabled(True)
        self.start_button.setText("Dừng" if on else "Chạy lại")
        self.write.setEnabled(not on and not self._refusal)
        self.copy_button.setEnabled(not on and bool(self.outcomes))

    def _open(self) -> None:
        self.progress.setText("Đang mở phiên…")

        def ready(session: Session) -> None:
            self._session = session
            self._next()

        self.workspace.open_session(ready, lambda error: self._finish(f"Không mở được phiên: {error}"), self, watched=False)

    def _next(self) -> None:
        if self._stopped:
            self._keep_only_cleanup()
        if not self._waiting:
            self._finish()
            return
        check = self._waiting.pop(0)
        self._dirty = self._dirty or check.writes
        number = len(self.outcomes) + 1
        self.progress.setText(f"Đang chạy {number}/{number + len(self._waiting)}: {check.group}, {check.name}")
        started = time.monotonic()
        self._slow = False
        self._limit.start(int(self.LIMIT * 1000))

        def record(state: str, note: str) -> None:
            self._limit.stop()
            self.outcomes.append(Outcome(check.group, check.name, state, note, time.monotonic() - started))
            self.table.show_rows([self._row(number, item) for number, item in enumerate(self.outcomes, 1)])
            self.table.scrollToBottom()

        def done(result) -> None:
            try:
                note = check.show(result) if check.show else result
            except Exception as error:
                record(*selfcheck.judge(error))
            else:
                self._dirty = self._dirty and not check.cleans
                record(OK, note or "")
            self._next()

        def failed(error: Exception) -> None:
            state, note = selfcheck.judge(error)
            if self._slow:
                state, note = WRONG, f"quá {self.LIMIT} giây nên đã dừng"
            elif self._stopped and "ORA-01013" in note:
                state, note = SKIPPED, "bị dừng giữa chừng"
            record(state, note)
            if self._session.alive:
                self._next()
            elif self._dirty and not check.cleans:      # mất kết nối giữa phần ghi: mở phiên khác để xóa đối tượng tạm
                self._keep_only_cleanup()
                self._open()
            else:
                self._finish("Mất kết nối nên không kiểm tra tiếp được.")

        self._session.submit(check.run, done, failed, self)

    def _keep_only_cleanup(self) -> None:
        kept = [check for check in self._waiting if check.cleans and self._dirty]
        self._unrun += len(self._waiting) - len(kept)
        self._waiting = kept

    def _too_slow(self) -> None:
        self._slow = True
        self._session.cancel()

    @staticmethod
    def _page_check(page: Page) -> Check:
        """Đọc và vẽ một trang giám sát bằng số liệu thật; đọc hai lần vì nhiều cột là hiệu số giữa hai lần đo."""
        page.resize(1100, 700)
        job = page.job()

        def show(readings: list) -> None:
            caught = []
            hook, sys.excepthook = sys.excepthook, lambda kind, error, trace: caught.append(error)      # lỗi lúc vẽ bảng đi đường này
            try:
                for data in readings:
                    page.fill(data)
                    page.grab()
            finally:
                sys.excepthook = hook
            if caught:
                raise caught[0]

        return Check(selfcheck.PAGES, page.title, lambda connection: [job(connection), job(connection)], show)

    # Kết quả

    @staticmethod
    def _row(number: int, item: Outcome) -> Row:
        return {"number": number, "group": item.group, "name": item.name, "state": item.state, "verdict": _VERDICTS[item.state],
                "time": f"{units.number(item.seconds, 2)} giây", "note": item.note}

    def _finish(self, problem: str = "") -> None:
        self._limit.stop()
        self._unrun += len(self._waiting)
        self._waiting = []
        if self._session:
            self._session.close()
            self._session = None
        self._stage.release()
        self._stage.deleteLater()
        self._stage = None
        self._set_running(False)
        self.progress.clear()
        self._sum_up(problem)
        if self._leaving:
            super().reject()

    def _sum_up(self, problem: str) -> None:
        count = {state: sum(item.state == state for item in self.outcomes) for state in _MARKS}
        parts = [f"{count[OK]} mục đúng"]
        parts += [f"{count[state]} {text}" for state, text in (
            (WRONG, "mục chưa đúng"), (DENIED, "mục thiếu quyền xem"), (SKIPPED, "mục bỏ qua")) if count[state]]
        parts += [f"{self._unrun} mục chưa chạy"] if self._unrun else []
        advice = [problem] if problem else []
        if self._dirty:     # chỉ xảy ra khi mất kết nối đúng lúc đang dọn
            advice.append("Đối tượng tạm có thể còn sót, hãy chạy:\n" + "\n".join(f"{sql};" for sql in selfcheck.cleanup(self._name)))
        if count[WRONG]:
            advice.append("Bấm “Sao chép kết quả” rồi gửi cho người làm ứng dụng.")
        tone = "error" if count[WRONG] or problem or self._dirty else "warning" if self._unrun or count[DENIED] else "success"
        self.banner.say(", ".join(parts) + ".", "\n".join(advice), tone)
        if count[WRONG] or count[DENIED]:
            self.table.sort_by("verdict", False)
        self.table.refit()
        self.table.scrollToTop()
