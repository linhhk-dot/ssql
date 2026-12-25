"""Cửa sổ Giám sát: danh sách trang bên trái, trang đang xem bên phải.

Cửa sổ có phiên riêng nên truy vấn chậm ở đây không làm chờ các SQL Window, và chỉ đọc
số liệu khi đang hiện trên màn hình. Lệnh quản trị (thêm datafile, ngắt phiên...) chạy trên
một phiên khác nữa, mở lúc cần và đóng ngay khi xong.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from PyQt6.QtCore import QDateTime, QObject, QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QStackedWidget, QToolButton,
    QVBoxLayout,
)

from ... import config
from ...core import admin, units
from ...core.errors import error_code, hint_for, is_connection_lost
from ...core.splitter import DDL
from ...db import executor
from ...db import monitor as source
from ...db.session import Session
from .. import icons
from ..dialogs import choose, show_error
from ..table import Row
from ..widgets import Banner, Card, label
from ..windows import READ_ONLY_MESSAGE, WorkWindow
from .base import Page, sql_of
from .lists import AlertPage, IoPage, LongPage, ParametersPage, RedoPage, TopSqlPage, UndoTempPage
from .overview import OverviewPage
from .sessions import LocksPage, ProcessesPage, SessionsPage
from .storage import TablespacePage

PAGES: tuple[type[Page], ...] = (
    OverviewPage, SessionsPage, ProcessesPage, LocksPage, TopSqlPage, IoPage, TablespacePage, UndoTempPage, RedoPage,
    LongPage, ParametersPage, AlertPage,
)
_INTERVALS = {0: "Tắt", 5: "5 giây", 10: "10 giây", 30: "30 giây", 60: "1 phút", 300: "5 phút"}
_REOPEN_AFTER = 30      # giây; phiên vừa mở mà đã bị ngắt thì đừng tự mở lại mãi


class MonitorWindow(WorkWindow):
    icon_name = "pulse"
    can_run = can_save = False
    sql_wanted = pyqtSignal(str, str)       # nội dung, tên tab

    def __init__(self, workspace, completer, title: str = "Giám sát") -> None:
        super().__init__(workspace, completer, title)
        self.me: Row | None = None              # phiên của chính cửa sổ này
        self.privileges: set[str] | None = None
        self.place = ""                         # "UAT trên máy ebs-uat"
        self._session: Session | None = None
        self._opened_at = 0.0
        self._opening = False
        self._worker: Session | None = None     # đang chạy lệnh quản trị
        self.generation = 0                     # đổi mỗi lần kết nối đổi, để bỏ kết quả của kết nối cũ
        self._settings = QSettings(str(config.config_dir() / "window.ini"), QSettings.Format.IniFormat)
        self._pages: dict[str, Page] = {}
        self._about = ""                        # thông báo đang hiện nói về trang ("page") hay lệnh ("command")

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setAccessibleName("Trang giám sát")
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setFixedWidth(160)
        for page in PAGES:
            item = QListWidgetItem(icons.icon(page.icon, "muted"), page.title)
            item.setData(Qt.ItemDataRole.UserRole, page)
            item.setSizeHint(QSize(0, 34))
            self.nav.addItem(item)
        self.nav.setCurrentRow(0)
        self.nav.currentRowChanged.connect(lambda _: self._page_changed())
        self.heading = label(kind="title")
        self.status = label(tone="muted", kind="small")
        self.interval = QComboBox(toolTip="Tự tải lại sau mỗi khoảng này, chỉ khi trang đang hiện trên màn hình")
        self.interval.setAccessibleName("Tự tải lại")
        for seconds, text in _INTERVALS.items():
            self.interval.addItem(text, seconds)
        self.interval.activated.connect(lambda _: self._interval_changed())
        self.reload_button = QToolButton(text="Tải lại", toolTip="Tải lại (F5)")
        self.reload_button.setIcon(icons.icon("refresh"))
        self.reload_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.reload_button.clicked.connect(lambda: self.reload())
        shortcut = QShortcut(QKeySequence("F5"), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self.reload)
        self.banner = Banner()
        self.copy_button = QPushButton("Sao chép lệnh cấp quyền", autoDefault=False)
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self._grant()))
        self.reconnect_button = QPushButton("Kết nối lại", autoDefault=False)
        self.reconnect_button.clicked.connect(lambda: self._open())
        self.hide_button = QPushButton("Đóng thông báo", autoDefault=False)
        self.hide_button.clicked.connect(self._hide_banner)
        for button in (self.copy_button, self.reconnect_button, self.hide_button):
            self.banner.add_action(button)
        self.stack = QStackedWidget()

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.heading)
        top.addWidget(self.status)
        top.addStretch()
        top.addWidget(label("Tự tải lại", "muted"))
        top.addWidget(self.interval)
        top.addWidget(self.reload_button)
        content = QVBoxLayout()
        content.setSpacing(8)
        content.addLayout(top)
        content.addWidget(self.banner)
        content.addWidget(self.stack, 1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 8, 8)
        layout.setSpacing(10)
        layout.addWidget(Card(self.nav, margin=6))
        layout.addLayout(content, 1)

        self._ticker = QTimer(self, interval=500)
        self._ticker.timeout.connect(self._tick)
        self._ticker.start()
        workspace.connected.connect(self._open)
        workspace.disconnected.connect(self._drop)
        self._open()

    # Phiên riêng

    def _open(self) -> None:
        self._drop()
        if not self.workspace.is_connected:
            return
        generation = self.generation
        self._opening = True
        self.status.setText("Đang mở phiên giám sát…")

        def ready(session: Session) -> None:
            if generation != self.generation:
                session.close()
                return
            self._opening, self._session, self._opened_at = False, session, time.monotonic()
            session.lost.connect(lambda _: self._lost(generation))
            session.submit(introduce, self._introduced, None, self)
            self.refresh()

        def failed(error: Exception) -> None:
            if generation == self.generation:
                self._opening = False
                self.show_failure(error)

        self.workspace.open_session(ready, failed, self, watched=False)

    def _introduced(self, found: tuple[list[Row], list[Row], list[Row]]) -> None:
        me, privileges, instance = found
        self.me = me[0] if me else None
        self.privileges = {row["name"] for row in privileges} if privileges else None
        if instance:
            self.place = f"instance {instance[0]['instance_name']}, máy {instance[0]['host_name']}"

    def _drop(self) -> None:
        """Bỏ phiên và mọi số liệu của kết nối cũ."""
        self._close_sessions()
        self.me, self.privileges, self.place = None, None, ""
        if self.running:
            self.set_running(False)
        for page in self._pages.values():
            self.stack.removeWidget(page)
            page.deleteLater()
        self._pages.clear()
        self._hide_banner()
        self._page_changed()

    def _close_sessions(self) -> None:
        self.generation += 1
        self._opening = False
        for session in (self._session, self._worker):
            if session:
                session.close()
        self._session = self._worker = None

    def _lost(self, generation: int) -> None:
        """Phiên giám sát không giữ gì của người dùng, nên bị ngắt thì chỉ cần mở lại."""
        if generation == self.generation:
            self._session = None
            if time.monotonic() - self._opened_at >= _REOPEN_AFTER:
                self._open()

    @property
    def busy(self) -> bool:
        return self.running or bool(self._session and self._session.busy)

    def release(self) -> None:
        self._ticker.stop()
        self.workspace.connected.disconnect(self._open)
        self.workspace.disconnected.disconnect(self._drop)
        self._close_sessions()

    # Trang

    @property
    def page(self) -> Page:
        """Trang đang chọn; tạo khi mở lần đầu."""
        kind: type[Page] = self.nav.currentItem().data(Qt.ItemDataRole.UserRole)
        if kind.name not in self._pages:
            self._pages[kind.name] = kind(self)
            self.stack.addWidget(self._pages[kind.name])
        return self._pages[kind.name]

    def show_page(self, name: str, about: Any = None) -> Page:
        self.nav.setCurrentRow([page.name for page in PAGES].index(name))
        if about is not None:
            self.page.look_for(about)
        return self.page

    def _page_changed(self) -> None:
        page = self.page
        self.stack.setCurrentWidget(page)
        self.heading.setText(page.title)
        self.interval.setCurrentIndex(max(0, self.interval.findData(self._every(page))))
        self.status.setText(page.stamp)
        if not self.running:
            self._hide_banner()
        if page.loaded_at is None or page.paused:
            self.refresh()

    def _every(self, page: Page) -> int:
        try:
            return int(self._settings.value(f"monitor/{page.name}", page.every))
        except ValueError:      # file cấu hình bị sửa hỏng
            return page.every

    def _interval_changed(self) -> None:
        self._settings.setValue(f"monitor/{self.page.name}", self.interval.currentData())
        self.page.paused = False

    def _tick(self) -> None:
        page = self.page
        if not self._session or page.loading or page.paused or not self.isVisible() or self.window().isMinimized():
            return
        every = self._every(page)
        if every and page.loaded_at is not None:
            if time.monotonic() - page.loaded_at >= min(every, page.next_wait() or every):
                self.refresh(quiet=True)

    # Đọc số liệu

    def reload(self) -> None:
        """Người dùng bấm Tải lại: nếu phiên đã mất thì mở lại luôn."""
        if self._session is None and not self._opening and self.workspace.is_connected:
            self._open()
        else:
            self.refresh()

    def refresh(self, quiet: bool = False) -> None:
        page = self.page
        if self._session is None:
            if not self.workspace.is_connected:
                self.status.setText("Chưa kết nối. Bấm Ctrl+L để kết nối.")
            return
        if page.loading:
            return
        page.loading, page.paused = True, False
        started = time.monotonic()
        if not quiet:
            self.status.setText("Đang đọc…")

        def finished() -> None:
            page.loading = False
            if page.again:
                page.again = False
                if page is self.page:
                    self.refresh()
                else:
                    page.paused = True      # đọc lại khi người dùng quay về trang này
            self.state_changed.emit()

        def done(data: Any) -> None:
            page.loaded_at = time.monotonic()
            page.stamp = f"{QDateTime.currentDateTime().toString('HH:mm:ss')}  ·  đọc trong {units.number(page.loaded_at - started, 2)} giây"
            if page is self.page:
                self.status.setText(page.stamp)
                if self._about == "page":
                    self._hide_banner()
            try:
                page.fill(data)
            finally:        # số liệu lạ làm hỏng một lần vẽ thì lần sau vẫn đọc được
                finished()

        def failed(error: Exception) -> None:
            page.paused, page.stamp = True, ""
            if page is self.page:
                self.show_failure(error)
            finished()

        self._session.submit(page.job(), done, failed, page)
        self.state_changed.emit()

    def ask(self, job: Callable, done: Callable[[Any], None], owner: QObject,
            failed: Callable[[Exception], None] | None = None) -> bool:
        """Truy vấn phụ, ví dụ chi tiết của dòng đang chọn. False nếu phiên không còn."""
        if self._session is None:
            return False
        self._session.submit(job, done, failed or self.show_failure, owner)
        return True

    def stop(self) -> None:
        if session := self._worker or self._session:
            session.cancel()

    # Thông báo

    def _grant(self) -> str:
        return f"grant select_catalog_role to {self.workspace.user};"

    def _hide_banner(self) -> None:
        self._about = ""
        self.banner.hide()
        for button in (self.copy_button, self.reconnect_button, self.hide_button):
            button.hide()

    def _tell(self, title: str, detail: str, tone: str, about: str = "page") -> None:
        self._hide_banner()
        self._about = about
        self.banner.say(title, detail, tone)

    def show_failure(self, error: Exception) -> None:
        message = str(error)
        code = error_code(message)
        self.status.clear()
        if code in source.NOT_ALLOWED:
            self._tell(f"User {self.workspace.user} chưa được xem số liệu này.",
                       f"Nhờ DBA chạy lệnh  {self._grant()}  rồi kết nối lại, hoặc kết nối bằng user có quyền DBA.\n{message}", "warning")
            self.copy_button.show()
        elif code == "ORA-01013":
            self._tell("Đã dừng.", "Bấm Tải lại để đọc tiếp.", "info")
        else:
            hint = hint_for(message)
            self._tell(hint or "Không đọc được số liệu.", message, "error")
            self.reconnect_button.setVisible(self._session is None)

    # Lệnh quản trị

    def set_running(self, on: bool) -> None:
        super().set_running(on)
        for page in self._pages.values():
            page.show_state()

    def lacks(self, privilege: str) -> bool:
        """Chắc chắn thiếu quyền; chưa đọc được danh sách quyền thì cứ để Oracle trả lời."""
        return self.privileges is not None and privilege not in self.privileges

    def run_command(self, title: str, sql: str, finished: str, generation: int, succeeded: Callable[[], None] = lambda: None) -> bool:
        """Chạy một lệnh DDL mà người dùng vừa đồng ý. False nếu không chạy.

        ``generation`` lấy từ lúc mở hộp thoại: kết nối đã đổi từ đó tới giờ thì không chạy nữa.
        ``succeeded`` được gọi khi lệnh đã xong, trước lúc đọc lại số liệu.
        """
        shown = sql + ";"
        profile = self.workspace.profile
        if profile and profile.environment == "PROD":
            if choose(self, title, f"{profile.title} là database PROD. Chạy lệnh này?", ["Chạy trên PROD"], shown, careful=True) != 0:
                return False
        if problem := (
            "Kết nối vừa thay đổi nên lệnh chưa được chạy. Hãy làm lại." if generation != self.generation else
            "Đang chạy một lệnh khác, hãy chờ xong." if self.running else READ_ONLY_MESSAGE if self.workspace.read_only else ""
        ):
            show_error(self, title, problem)
            return False
        self.set_running(True)
        self._tell("Đang chạy trên máy chủ… File lớn có thể mất vài phút.", shown, "info", "command")

        def close(message: str, detail: str, tone: str) -> None:
            if self._worker:
                self._worker.close()
                self._worker = None
            self.set_running(False)
            self._tell(message, detail, tone, "command")
            self.hide_button.show()
            for page in self._pages.values():
                page.paused = page.paused or page is not self.page      # đọc trước lệnh này nên đã cũ: quay lại thì đọc lại
            self.page.choice_changed()

        def done(_: Any) -> None:
            if generation == self.generation:
                succeeded()
                close(finished, shown, "success")

        def failed(error: Exception) -> None:
            if generation != self.generation:
                return
            message = str(error)
            if error_code(message) == "ORA-00031":      # đã nhận lệnh ngắt, đang hoàn tác
                close(hint_for(message), shown, "success")
            else:
                close(hint_for(message) or "Lệnh không chạy được.", f"{message}\n{shown}", "error")

        def ready(session: Session) -> None:
            if generation != self.generation:
                session.close()
                return
            self._worker = session
            session.submit(lambda connection: executor.execute(connection, sql, DDL), done, failed, self)

        self.workspace.open_session(ready, failed, self, watched=False)
        return True

    def is_mine(self, row: Row) -> bool:
        """Phiên của chính ứng dụng này."""
        return bool(self.me) and all(self.me[name] == row.get(name) for name in ("machine", "process"))

    def may_kill(self, row: Row | None) -> bool:
        return bool(row and row.get("type") == "USER" and row["status"] != "KILLED" and not self.is_mine(row)
                    and not self.running and not self.workspace.read_only)

    def kill(self, row: Row | None) -> None:
        if not self.may_kill(row):
            return
        sql = admin.kill_session(row["sid"], row["serial"])
        lines = [f"{title}: {row[name]}" for name, title in (
            ("username", "User"), ("machine", "Máy trạm"), ("osuser", "User máy trạm"), ("program", "Chương trình"), ("module", "Module"),
        ) if row.get(name)]
        lines += ["", "Thay đổi chưa commit của phiên đó sẽ bị hủy."]
        if self.lacks("ALTER SYSTEM"):
            lines.append(f"User {self.workspace.user} không có quyền ALTER SYSTEM nên Oracle sẽ từ chối.")
        who, generation = f"{row['sid']},{row['serial']}", self.generation
        if choose(self, "Ngắt phiên", f"Ngắt phiên {who}?", ["Ngắt phiên"], "\n".join([*lines, "", sql + ";"]), careful=True) == 0:
            self.run_command("Ngắt phiên", sql, f"Đã ngắt phiên {who}.", generation)

    def open_sql(self, row: Row | None) -> None:
        sql_id, child = sql_of(row or {})
        if not sql_id:
            return

        def done(found: Row | None) -> None:
            if found and found["full_text"]:
                self.sql_wanted.emit(found["full_text"].replace("\0", "").strip() + "\n", sql_id)
            else:
                self._tell("Câu SQL này không còn trong bộ nhớ của Oracle.", f"SQL ID {sql_id}", "info")

        self.ask(lambda connection: source.sql_details(connection, sql_id, child), done, self)


def introduce(connection) -> tuple[list[Row], ...]:
    """(phiên của mình, quyền đang có, instance). Thiếu quyền xem phần nào thì phần đó rỗng."""
    found = []
    for sql in (source.MYSELF, source.PRIVILEGES, source.INSTANCE):
        try:
            found.append(source.select(connection, sql))
        except Exception as error:
            if is_connection_lost(str(connection.convert_error(error))):
                raise
            found.append([])
    return tuple(found)
