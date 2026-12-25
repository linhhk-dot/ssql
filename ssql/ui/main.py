"""Cửa sổ chính."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QEventLoop, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QApplication, QDockWidget, QFileDialog, QHBoxLayout, QMainWindow, QMenuBar, QMessageBox,
    QStackedWidget, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from .. import APP_NAME, __version__, config, system
from ..core.source import template, typed_name
from ..core.testblock import build_test_block
from ..db import dictionary
from ..db.dictionary import DbObject
from ..drafts import Drafts
from . import icons, theme
from .browser import ObjectBrowser
from .completion import Completer
from .dialogs import SettingsDialog, ask, choose, message_box, show_error
from .login import LoginDialog
from .monitor import PAGES, MonitorWindow
from .selfcheck import SelfCheckDialog
from .welcome import WelcomePage
from .widgets import Badge, Glyph, Strip, label
from .windows import ProgramWindow, SqlWindow, TestWindow, WorkWindow, settle
from .workspace import Workspace

_DRAFT_INTERVAL_MS = 5_000
_STOP_WAIT = 10     # giây chờ máy chủ dừng lệnh khi thoát hay đổi kết nối
_PROGRAM_SUFFIXES = {".pck", ".pks", ".pkb", ".prc", ".fnc", ".trg", ".tps", ".tpb", ".pls"}


def wait_until(condition: Callable[[], bool], seconds: float) -> bool:
    """Chờ tối đa bấy nhiêu giây mà giao diện vẫn chạy."""
    loop, deadline = QEventLoop(), time.monotonic() + seconds
    timer = QTimer(interval=50)
    timer.timeout.connect(lambda: loop.quit() if condition() or time.monotonic() > deadline else None)
    timer.start()
    if not condition():
        loop.exec()
    return condition()


class MainWindow(QMainWindow):
    def __init__(self, workspace: Workspace) -> None:
        super().__init__()
        self.workspace = workspace
        self.completer = Completer(workspace)
        self._counter = 0
        self._closed: list[tuple[str, str]] = []    # (tên, nội dung) các tab SQL vừa đóng
        self.setWindowIcon(icons.app_icon())
        self.resize(1320, 820)
        self._build_header()

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(lambda _: self._refresh())
        self.pages = QStackedWidget()
        welcome = WelcomePage()
        welcome.connect_wanted.connect(self.login)
        welcome.sql_wanted.connect(lambda: self.new_sql())
        welcome.open_wanted.connect(self.open_file)
        self.pages.addWidget(welcome)
        self.pages.addWidget(self.tabs)
        self.setCentralWidget(self.pages)
        welcome.setFocus()      # sau khi đã nằm trong cửa sổ, nếu không Qt bỏ qua

        self.browser = ObjectBrowser(workspace)
        dock = QDockWidget("Object Browser", self)
        dock.setObjectName("browser")
        dock.setTitleBarWidget(self.browser.title_bar)
        dock.setWidget(self.browser)
        self.browser.close_wanted.connect(dock.hide)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        self.resizeDocks([dock], [290], Qt.Orientation.Horizontal)
        self.dock = dock

        self._build_actions()
        self._build_status()
        browser = self.browser
        browser.query_wanted.connect(self.query_object)
        browser.edit_wanted.connect(self.edit_object)
        browser.ddl_wanted.connect(self.show_ddl)
        browser.test_wanted.connect(self.test_object)
        browser.insert_wanted.connect(self._insert_name)
        browser.failed.connect(lambda text: self.statusBar().showMessage(text, 8000))
        workspace.connected.connect(self._connection_changed)
        workspace.disconnected.connect(self._drop_own_sessions)
        workspace.disconnected.connect(self._connection_changed)
        # Xếp hàng: cửa sổ đang chạy phải nhận lỗi của nó xong rồi mới hỏi người dùng.
        workspace.lost.connect(self._connection_lost, Qt.ConnectionType.QueuedConnection)
        workspace.transaction_changed.connect(self._refresh)

        self._ticker = QTimer(self, interval=200)
        self._ticker.timeout.connect(self._tick)
        self._elapsed = 0
        self._drafts = Drafts(config.data_dir())
        self._draft_timer = QTimer(self, interval=_DRAFT_INTERVAL_MS)
        self._draft_timer.timeout.connect(self.save_drafts)
        self._draft_timer.start()
        state = QSettings(str(config.config_dir() / "window.ini"), QSettings.Format.IniFormat)
        self._state = state
        if geometry := state.value("geometry"):
            self.restoreGeometry(geometry)
        if layout := state.value("layout"):
            self.restoreState(layout)
        self.restore_drafts()
        self._refresh()

    # Dựng giao diện

    def _build_header(self) -> None:
        """Thanh đầu: tên ứng dụng, menu, kết nối hiện tại, nút sáng/tối và dải hoa văn."""
        self.menu = QMenuBar()
        self.menu.setNativeMenuBar(False)
        self.environment_badge = Badge()
        self.connection_label = QToolButton(toolTip="Đổi kết nối (Ctrl+L)")
        self.connection_label.clicked.connect(self.login)
        self.appearance_button = QToolButton(toolTip="Đổi giao diện sáng/tối")
        self.appearance_button.setIconSize(QSize(18, 18))
        self.appearance_button.clicked.connect(self._switch_appearance)
        for button in (self.connection_label, self.appearance_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        name = label(APP_NAME)
        name.setObjectName("brand")
        bar = QWidget()
        bar.setObjectName("header")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 5, 8, 5)
        row.setSpacing(8)
        row.addWidget(Glyph.of(icons.app_icon(), 28))
        row.addWidget(name)
        row.addWidget(self.menu, 1, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.environment_badge)
        row.addWidget(self.connection_label)
        row.addWidget(self.appearance_button)
        header = QWidget()
        box = QVBoxLayout(header)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(bar)
        box.addWidget(Strip())
        self.setMenuWidget(header)
        theme.notifier.changed.connect(self._show_appearance)
        self._show_appearance()

    def _show_appearance(self) -> None:
        self.appearance_button.setIcon(icons.icon("dark" if theme.current() is theme.LIGHT else "light", "on_header"))

    def _switch_appearance(self) -> None:
        settings = self.workspace.settings
        settings.appearance = "dark" if theme.current() is theme.LIGHT else "light"
        self._save_settings()
        theme.apply(QApplication.instance(), settings.appearance)

    def _action(self, menu, label: str, handler, shortcut: str | list[str] = "", icon: str = "", tone: str = "text") -> QAction:
        action = QAction(label, self)
        shortcuts = [shortcut] if isinstance(shortcut, str) else shortcut
        action.setShortcuts([QKeySequence(item) for item in shortcuts if item])
        if icon:
            action.setIcon(icons.icon(icon, tone))
        plain = label.rstrip("…")
        action.setToolTip(f"{plain} ({shortcuts[0]})" if shortcuts[0] else plain)
        action.triggered.connect(lambda _=False: handler())
        menu.addAction(action)
        return action

    def _build_actions(self) -> None:
        bar = self.menu
        file = bar.addMenu("Tệp")
        self.new_sql_action = self._action(file, "SQL Window mới", self.new_sql, "Ctrl+N", "sql")
        self.new_test_action = self._action(file, "Test Window mới", self.new_test, "Ctrl+Shift+N", "test")
        programs = file.addMenu("Program Window mới")
        programs.setIcon(icons.icon("program"))
        for name, kinds in {
            "Package": ("PACKAGE", "PACKAGE BODY"), "Procedure": ("PROCEDURE",),
            "Function": ("FUNCTION",), "Trigger": ("TRIGGER",),
        }.items():
            self._action(programs, name, lambda kinds=kinds: self.new_program(kinds))
        file.addSeparator()
        self.open_action = self._action(file, "Mở file…", self.open_file, "Ctrl+O", "open")
        self.save_action = self._action(file, "Lưu", lambda: self.current and self.current.save(), "Ctrl+S", "save")
        self.save_as_action = self._action(file, "Lưu thành…", lambda: self.current and self.current.save_as(), "Ctrl+Shift+S")
        file.addSeparator()
        self.close_action = self._action(file, "Đóng cửa sổ này", lambda: self.close_tab(self.tabs.currentIndex()), "Ctrl+W")
        self._action(file, "Mở lại tab SQL vừa đóng", self.reopen_tab, "Ctrl+Shift+T")
        self._action(file, "Thoát", self.close, "Ctrl+Q")

        edit = bar.addMenu("Sửa")
        def on_pane(act) -> object:
            """Chỉ làm khi cửa sổ đang mở có ô soạn thảo (Giám sát thì không, Program đang tải thì chưa)."""
            return lambda: self.current and self.current.panes and act(self.current.pane)

        on_editor = lambda method, *args: on_pane(lambda pane: getattr(pane.editor, method)(*args))
        self._action(edit, "Hoàn tác", on_editor("undo"), "Ctrl+Z")
        self._action(edit, "Làm lại", on_editor("redo"), ["Ctrl+Y", "Ctrl+Shift+Z"])
        edit.addSeparator()
        self._action(edit, "Tìm và thay thế", on_pane(lambda pane: pane.open_bar()), "Ctrl+F")
        self._action(edit, "Tìm tiếp", on_pane(lambda pane: pane.find(True)), "F3")
        edit.addSeparator()
        self._action(edit, "Bật/tắt chú thích", on_editor("toggle_comment"), "Ctrl+/")
        self._action(edit, "Chữ hoa", on_editor("change_case", True), "Ctrl+Shift+U")
        self._action(edit, "Chữ thường", on_editor("change_case", False), "Ctrl+U")
        self._action(edit, "Nhân đôi dòng", on_editor("duplicate_line"), "Ctrl+D")

        run = bar.addMenu("Phiên")
        self.connect_action = self._action(run, "Kết nối…", self.login, "Ctrl+L", "connect")
        self.disconnect_action = self._action(run, "Ngắt kết nối", self.disconnect_database)
        run.addSeparator()
        self.run_action = self._action(run, "Chạy / Biên dịch", self.execute, "F8", "run", "cta_text")
        self.stop_action = self._action(run, "Dừng", self.stop, "Shift+Esc", "stop", "error")
        self.plan_action = self._action(run, "Explain Plan", lambda: self.current and self.current.explain(), "F5", "plan")
        run.addSeparator()
        self.commit_action = self._action(run, "Commit", lambda: self.finish_transaction(True), "F10", "commit", "success")
        self.rollback_action = self._action(run, "Rollback", lambda: self.finish_transaction(False), "Shift+F10", "rollback", "warning")

        monitor = bar.addMenu("Giám sát")
        self.monitor_action = self._action(monitor, "Mở cửa sổ Giám sát", self.open_monitor, "Ctrl+M", "pulse")
        monitor.addSeparator()
        for page in PAGES:
            self._action(monitor, page.title, lambda name=page.name: self.open_monitor(name), icon=page.icon)

        tools = bar.addMenu("Công cụ")
        toggle = self.dock.toggleViewAction()
        toggle.setText("Object Browser")
        toggle.setShortcut(QKeySequence("Ctrl+B"))
        tools.addAction(toggle)
        self._action(tools, "Cài đặt…", self.open_settings, "Ctrl+,")
        about = bar.addMenu("Trợ giúp")
        self.check_action = self._action(about, "Tự kiểm tra trên database này…", self.open_self_check)
        self._action(about, f"Giới thiệu {APP_NAME}", self.about)

        toolbar = QToolBar("Thanh công cụ")
        toolbar.setObjectName("toolbar")
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(20, 20))
        self.addToolBar(toolbar)
        groups = (
            (self.run_action, self.stop_action, self.plan_action),
            (self.commit_action, self.rollback_action),
            (self.new_sql_action, self.new_test_action, self.open_action, self.save_action),
            (self.monitor_action, self.connect_action),
        )
        for index, group in enumerate(groups):
            if index:
                toolbar.addSeparator()
            toolbar.addActions(group)
        for action, style in (
            (self.run_action, "primary"), (self.commit_action, "outlined"), (self.rollback_action, "outlined"), (self.monitor_action, ""),
        ):
            button = toolbar.widgetForAction(action)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setObjectName(style)
        self.run_action.setIconText("Chạy")
        self.monitor_action.setIconText("Giám sát")
        self.run_action.setIconVisibleInMenu(False)     # biểu tượng trắng, chỉ hợp với nút đậm
        gap = QWidget()
        gap.setFixedWidth(8)
        toolbar.addWidget(gap)
        self.transaction_label = Badge()
        self.transaction_label.show_kind("pending", "Chưa commit")
        self._transaction_shown = toolbar.addWidget(self.transaction_label)

    def _build_status(self) -> None:
        self.position_label = label()
        self.position_label.setContentsMargins(8, 2, 10, 2)
        status = self.statusBar()
        status.setSizeGripEnabled(False)
        status.addPermanentWidget(self.position_label)

    # Trạng thái

    @property
    def current(self) -> WorkWindow | None:
        return self.tabs.currentWidget()

    def windows(self) -> list[WorkWindow]:
        return [self.tabs.widget(index) for index in range(self.tabs.count())]

    def _refresh(self) -> None:
        window = self.current
        self.pages.setCurrentIndex(1 if window else 0)
        for index, item in enumerate(self.windows()):
            star = " •" if item.modified and (item.path or not isinstance(item, SqlWindow)) else ""
            self.tabs.setTabText(index, item.tab_title.replace("&", "&&") + star)
            self.tabs.setTabToolTip(index, str(item.path or item.tab_title))
        connected = self.workspace.is_connected
        session = window.transaction_session if window else self.workspace.main
        pending = bool(connected and session and session.pending)
        running = bool(window and window.running)
        self.close_action.setEnabled(window is not None)
        for action in (self.save_action, self.save_as_action):
            action.setEnabled(window is not None and window.can_save)
        self.run_action.setEnabled(connected and window is not None and window.can_run and not running)
        self.plan_action.setEnabled(connected and window is not None and window.can_explain and not running)
        self.stop_action.setEnabled(bool(window and window.busy))
        self.commit_action.setEnabled(pending and not running)
        self.rollback_action.setEnabled(pending and not running)
        self.disconnect_action.setEnabled(connected)
        self.check_action.setEnabled(connected)
        self._transaction_shown.setVisible(pending)
        if window and window.panes:
            line, column = window.editor.getCursorPosition()
            self.position_label.setText(f"Dòng {line + 1}, cột {column + 1}")
        else:
            self.position_label.clear()
        if running and not self._ticker.isActive():
            self._elapsed = 0
            self._ticker.start()
        elif not running and self._ticker.isActive():
            self._ticker.stop()
            self.statusBar().clearMessage()

    def _tick(self) -> None:
        self._elapsed += self._ticker.interval()
        if self._elapsed >= 400:
            self.statusBar().showMessage(f"Đang chạy… {self._elapsed / 1000:.1f} giây (Shift+Esc để dừng)")

    def _connection_changed(self) -> None:
        profile = self.workspace.profile
        connected = self.workspace.is_connected
        self.environment_badge.setVisible(connected)
        self.connection_label.setIcon(icons.icon("lock", "on_header") if connected and profile.read_only else QIcon())
        self.connection_label.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        if connected:
            connection = self.workspace.main.connection
            self.environment_badge.show_kind(profile.environment)
            self.connection_label.setText(f"{connection.username}@{profile.title}  ·  Oracle {connection.version}")
            mode = "Chỉ đọc. " if profile.read_only else ""
            self.connection_label.setToolTip(f"{mode}Driver: {connection.driver}. Bấm để đổi kết nối (Ctrl+L)")
            self.setWindowTitle(f"{profile.title} ({profile.environment}) - {APP_NAME}")
            if self.workspace.settings.separate_sessions:
                for window in self.windows():
                    if isinstance(window, SqlWindow) and not window.owns_session:
                        window.use_own_session()
        else:
            self.connection_label.setText("Chưa kết nối")
            self.connection_label.setToolTip("Kết nối (Ctrl+L)")
            self.setWindowTitle(APP_NAME)
        self._refresh()

    def _drop_own_sessions(self) -> None:
        for window in self.windows():
            if isinstance(window, SqlWindow):
                window.drop_own_session()

    def _connection_lost(self, message: str) -> None:
        self.environment_badge.hide()
        self.connection_label.setIcon(icons.icon("error", "lost"))
        self.connection_label.setText("Mất kết nối")
        self._refresh()
        detail = "Các thay đổi chưa commit đã bị Oracle hủy. Nội dung đang soạn vẫn còn nguyên.\n\n" + message
        again = choose(self, "Mất kết nối", "Kết nối tới Oracle đã bị ngắt.", ["Kết nối lại"], detail) == 0
        if again and self._leave("Kết nối lại"):    # tab có phiên riêng có thể còn sống và còn thay đổi
            self.statusBar().showMessage("Đang kết nối lại…")
            self.workspace.reconnect(
                self.statusBar().clearMessage,
                lambda error: (self.statusBar().clearMessage(), show_error(self, "Không kết nối lại được", error)),
            )

    # Kết nối

    def login(self) -> None:
        dialog = LoginDialog(self.workspace, self, lambda: self._leave("Đổi kết nối", dialog))
        answer = dialog.exec()
        dialog.deleteLater()
        if answer == LoginDialog.RESTART:
            self.restart()
        elif self.workspace.is_connected and not self.tabs.count():
            self.new_sql()

    def restart(self) -> None:
        """Mở lại ứng dụng. Cần khi vừa chọn Instant Client."""
        if self.close():
            os.environ.pop("SSQL_RESTARTED", None)
            system.restart()

    def disconnect_database(self) -> None:
        if self._leave("Ngắt kết nối"):
            self.workspace.disconnect()

    def _leave(self, title: str, parent: QWidget | None = None) -> bool:
        """Gọi trước khi rời kết nối: dừng lệnh đang chạy, rồi hỏi về thay đổi chưa commit của mọi phiên.

        False là ở lại: người dùng hủy, hoặc commit bị lỗi.
        """
        parent = parent or self
        if not self._stop_running(title, parent):
            return False
        sessions = {self.workspace.main, *(w.session for w in self.windows() if isinstance(w, SqlWindow))}
        return settle(parent, title, [session for session in sessions if session])

    def _stop_running(self, title: str, parent: QWidget) -> bool:
        running = [window for window in self.windows() if window.running]
        if not running:
            return True
        names = ", ".join(f"“{window.title}”" for window in running)
        if choose(parent, title, f"{names} đang chạy lệnh.", ["Dừng lệnh"], "Lệnh đang chạy dở sẽ bị hủy.") != 0:
            return False
        for window in running:
            window.stop()
        if wait_until(lambda: not any(window.running for window in running), _STOP_WAIT):
            return True
        return choose(
            parent, title, "Máy chủ chưa dừng được lệnh.", ["Vẫn tiếp tục"],
            "Nếu tiếp tục, kết nối bị ngắt ngang và Oracle hủy mọi thay đổi chưa commit.", careful=True,
        ) == 0

    def finish_transaction(self, commit: bool) -> None:
        window = self.current
        session = window.transaction_session if window else self.workspace.main
        if not session or not session.alive:
            return
        action = session.commit if commit else session.rollback
        action(
            lambda _: self.statusBar().showMessage("Đã commit" if commit else "Đã rollback", 4000),
            lambda error: show_error(self, "Không commit được" if commit else "Không rollback được", error), self,
        )

    # Cửa sổ con

    def _next_title(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix} {self._counter}"

    def add_window(self, window: WorkWindow) -> WorkWindow:
        index = self.tabs.addTab(window, icons.icon(window.icon_name, "muted"), "")
        window.title_changed.connect(self._refresh)
        window.state_changed.connect(self._refresh)
        self.tabs.setCurrentIndex(index)
        if window.panes:
            window.editor.zoom_wanted.connect(self._zoom)
            window.editor.setFocus()
        self._refresh()
        return window

    def new_sql(self, text: str = "", title: str = "", run: bool = False) -> SqlWindow:
        """``run``: chạy luôn, sau khi có phiên riêng nếu cài đặt bảo thế."""
        window = SqlWindow(self.workspace, self.completer, title or self._next_title("SQL"), text)
        self.add_window(window)
        self._give_session(window, window.execute if run else None)
        return window

    def _give_session(self, window: SqlWindow, then=None) -> None:
        if self.workspace.settings.separate_sessions and self.workspace.is_connected:
            window.use_own_session(then)
        elif then:
            then()

    def new_test(self) -> TestWindow:
        return self.add_window(TestWindow(self.workspace, self.completer, self._next_title("Test")))

    def new_program(self, kinds: tuple[str, ...]) -> ProgramWindow:
        window = ProgramWindow(self.workspace, self.completer, self._next_title(kinds[0].capitalize()))
        for kind in kinds:
            window.add_part("Body" if "BODY" in kind else "Spec", template(kind, "ten_moi"), saved=False)
        window.compiled.connect(self.completer.clear)
        return self.add_window(window)

    def open_monitor(self, page: str = "") -> MonitorWindow:
        """Chỉ có một cửa sổ Giám sát; mở lần nữa là quay lại nó."""
        window = next((item for item in self.windows() if isinstance(item, MonitorWindow)), None)
        if window is None:
            window = MonitorWindow(self.workspace, self.completer)
            window.sql_wanted.connect(self.new_sql)
            self.add_window(window)
        self.tabs.setCurrentWidget(window)
        if page:
            window.show_page(page)
        return window

    def open_file(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Mở file", "", WorkWindow.file_filter)
        for path in paths:
            self.open_path(path)

    def open_path(self, path: str) -> None:
        file = Path(path).resolve()
        for window in self.windows():
            if window.path and window.path.resolve() == file:       # đang mở rồi, mở lần nữa là hai bản lệch nhau
                self.tabs.setCurrentWidget(window)
                return
        kind = ProgramWindow if file.suffix.lower() in _PROGRAM_SUFFIXES else SqlWindow
        window = kind(self.workspace, self.completer, file.name)
        try:
            window.open_file(path)
        except OSError as error:
            window.deleteLater()
            show_error(self, "Không mở được file", error)
            return
        if isinstance(window, ProgramWindow):
            window.compiled.connect(self.completer.clear)
        self.add_window(window)

    def close_tab(self, index: int) -> None:
        window = self.tabs.widget(index)
        if window is None:
            return
        if window.running:
            self.statusBar().showMessage("Cửa sổ đang chạy lệnh, hãy dừng trước (Shift+Esc).", 5000)
            return
        if not window.confirm_close():
            return
        if isinstance(window, SqlWindow) and not window.path and window.editor.text().strip():
            self._closed.append((window.title, window.editor.text()))
        window.release()
        self.tabs.removeTab(index)
        window.deleteLater()
        self._refresh()

    def reopen_tab(self) -> None:
        if self._closed:
            title, text = self._closed.pop()
            self.new_sql(text, title)

    def execute(self) -> None:
        if self.current:
            self.current.execute()

    def stop(self) -> None:
        if self.current:
            self.current.stop()

    def _zoom(self, step: int) -> None:
        settings = self.workspace.settings
        lowest, highest = config.RANGES["font_size"]
        settings.font_size = max(lowest, min(highest, settings.font_size + step))
        self._apply_font()
        self._save_settings()

    def _apply_font(self) -> None:
        for window in self.windows():
            for pane in window.panes:
                pane.editor.set_font_size(self.workspace.settings.font_size)

    # Từ Object Browser

    def _qualified(self, target: DbObject) -> str:
        name = typed_name(target.name)
        return name if target.owner in (self.workspace.user, "PUBLIC") else f"{typed_name(target.owner)}.{name}"

    def query_object(self, target: DbObject) -> None:
        self.new_sql(f"select t.*\n  from {self._qualified(target)} t\n", target.name, run=True)

    def edit_object(self, target: DbObject) -> None:
        for window in self.windows():
            if isinstance(window, ProgramWindow) and window.shows(target):
                self.tabs.setCurrentWidget(window)
                return
        window = ProgramWindow(self.workspace, self.completer, target.name)
        window.load_object(target)
        window.compiled.connect(self.completer.clear)
        self.add_window(window)

    def show_ddl(self, target: DbObject) -> None:
        if self.workspace.spare:
            window = SqlWindow(self.workspace, self.completer, target.name)
            self.add_window(window)
            window.load_ddl(target, lambda: self._give_session(window))

    def test_object(self, target: DbObject, member: str | None) -> None:
        package, name = (target.name, member) if member else (None, target.name)
        call = self._qualified(target) + (f".{typed_name(member)}" if member else "")

        def done(arguments) -> None:
            self.statusBar().clearMessage()
            text, binds = build_test_block(call, arguments)
            self.add_window(TestWindow(self.workspace, self.completer, f"Test {name}", text, binds))

        def failed(error: Exception) -> None:
            self.statusBar().clearMessage()
            show_error(self, "Không đọc được tham số", error)

        self.statusBar().showMessage(f"Đang đọc tham số của {name}…")
        self.workspace.util.submit(lambda c: dictionary.arguments(c, target.owner, package, name), done, failed, self)

    def _insert_name(self, name: str) -> None:
        if self.current and self.current.panes:
            self.current.editor.insert_at_cursor(name)

    # Nháp: nội dung các SQL Window chưa lưu ra file, để không mất khi thoát hay sập

    def save_drafts(self) -> str:
        """Trả về lý do nếu không ghi được."""
        drafts = [
            {"title": window.title, "text": window.editor.text()}
            for window in self.windows()
            if isinstance(window, SqlWindow) and not window.path and window.editor.text().strip()
        ]
        try:
            self._drafts.save(drafts)
        except OSError as error:
            problem = f"Không lưu được bản nháp: {error.strerror or error}"
            self.statusBar().showMessage(problem, 8000)
            return problem
        return ""

    def restore_drafts(self) -> None:
        try:
            found = self._drafts.take()
        except OSError as error:
            self.statusBar().showMessage(f"Không mở được bản nháp: {error.strerror or error}", 8000)
            return
        for draft in found:
            self.new_sql(draft["text"], draft["title"])
            number = draft["title"].rpartition(" ")[2]
            if number.isdecimal():
                self._counter = max(self._counter, int(number))
        self.save_drafts()

    # Khác

    def _save_settings(self) -> None:
        if problem := config.try_save(self.workspace.settings):
            self.statusBar().showMessage(problem, 8000)

    def open_settings(self) -> None:
        settings = self.workspace.settings
        client = settings.instant_client
        if ask(SettingsDialog(settings, self)):
            self._save_settings()
            theme.apply(QApplication.instance(), settings.appearance)
            self._apply_font()
            if settings.instant_client != client:
                if choose(self, "Instant Client", "Cần mở lại ứng dụng để dùng Instant Client.", ["Mở lại ngay"]) == 0:
                    self.restart()

    def open_self_check(self) -> None:
        ask(SelfCheckDialog(self.workspace, self))

    def about(self) -> None:
        box = message_box(
            self, icons.app_icon(), f"Giới thiệu {APP_NAME}", f"{APP_NAME} {__version__}",
            "Công cụ làm việc với Oracle SQL và PL/SQL trên Linux và Windows. Mã nguồn mở, giấy phép GPL-3.0.\n\n"
            "Giao diện theo phong cách Redwood, hình và biểu tượng tự vẽ. "
            "Không phải sản phẩm của Oracle hay Allround Automations.", 72)
        box.addButton("Đóng", QMessageBox.ButtonRole.AcceptRole)
        ask(box)

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._may_close():
            event.ignore()
            return
        self._draft_timer.stop()
        self._drafts.close()
        self._state.setValue("geometry", self.saveGeometry())
        self._state.setValue("layout", self.saveState())
        self._state.sync()      # mở lại tại chỗ (restart) thì Qt không kịp tự ghi
        self.workspace.disconnect()
        event.accept()
        QApplication.quit()

    def _may_close(self) -> bool:
        """Hỏi về file trước, giao dịch sau: đổi ý ở câu hỏi nào thì cũng chưa mất gì."""
        for window in self.windows():
            if window.modified and (window.path or not isinstance(window, SqlWindow)):
                self.tabs.setCurrentWidget(window)
                if not window.confirm_close():
                    return False
        if not self._leave("Thoát"):
            return False
        problem = self.save_drafts()
        return not problem or choose(
            self, "Thoát", problem, ["Vẫn thoát"], "Nội dung các SQL Window chưa lưu ra file sẽ mất.", careful=True,
        ) == 0
