"""Hộp thoại đăng nhập và danh sách kết nối đã lưu."""

from __future__ import annotations

from dataclasses import replace
from typing import Callable

from PyQt6.QtCore import QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSizePolicy, QSpinBox, QStackedWidget, QStyle,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

from .. import APP_NAME, config, system
from ..config import PasswordStore, Profile
from ..core import tns
from ..core.errors import hint_for
from ..db.backend import NEEDS_THICK, DbError, RestartNeeded, check_instant_client
from . import theme
from .widgets import Banner, Field, Scene, fit_height, grid_of, label, paint_avatar, paint_badge
from .workspace import Probe, Workspace

_DRIVERS = {"auto": "Tự chọn", "thin": "Thin (không cần Oracle client)", "thick": "Thick (Instant Client)"}
_ID = Qt.ItemDataRole.UserRole


def address(profile: Profile) -> str:
    where = profile.tns_alias if profile.mode == "tns" else f"{profile.host}:{profile.port}/{profile.target}"
    return f"{profile.user}@{where}"


class _ProfileDelegate(QStyledItemDelegate):
    """Một kết nối đã lưu: ô chữ cái, tên, địa chỉ và huy hiệu môi trường."""

    def sizeHint(self, _option, _index) -> QSize:
        return QSize(0, 56)

    def paint(self, painter: QPainter | None, option, index) -> None:
        profile: Profile = index.data(_ID)
        colors = theme.current()
        area = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(area, QColor(colors.selected))
            painter.fillRect(QRectF(area.left(), area.top(), 4, area.height()), QColor(colors.accent))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(area, QColor(colors.caret_line))
        small = QFont(option.font)
        small.setPointSizeF(option.font.pointSizeF() - 2)
        paint_avatar(painter, QRectF(area.left() + 16, area.center().y() - 17, 34, 34), profile.title, option.font)
        left = area.left() + 62
        right = paint_badge(painter, area.right() - 12, area.top() + 18, profile.environment, small) - 6
        title = QFont(option.font)
        title.setBold(True)
        painter.setFont(title)
        painter.setPen(QColor(colors.text))
        line = QRectF(left, area.top() + 8, right - left, 21)
        painter.drawText(line, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
            profile.title, Qt.TextElideMode.ElideRight, int(line.width())))
        painter.setFont(small)
        painter.setPen(QColor(colors.muted))
        line = QRectF(left, area.top() + 29, area.right() - 12 - left, 18)
        painter.drawText(line, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
            address(profile), Qt.TextElideMode.ElideMiddle, int(line.width())))
        painter.restore()


class LoginDialog(QDialog):
    RESTART = 2     # kết quả của exec(): người dùng muốn mở lại ứng dụng

    def __init__(self, workspace: Workspace, parent: QWidget | None = None, leave: Callable[[], bool] = lambda: True) -> None:
        """``leave`` được hỏi ngay trước khi rời kết nối đang dùng; trả về False là ở lại."""
        super().__init__(parent)
        self.workspace = workspace
        self._leave = leave
        self._attempt: object | None = None     # lần kết nối hoặc kiểm tra đang chờ trả lời
        config.refresh_profiles(workspace.settings)
        self.setWindowTitle("Kết nối Oracle")
        self.resize(900, 610)
        self._profile = Profile()
        self._working = False       # đang chờ máy chủ trả lời
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.side = self._build_side()
        layout.addWidget(self.side)
        layout.addWidget(self._build_form(), 1)
        self._load_tns()
        self._reload()

    # Dựng giao diện

    def _build_side(self) -> QWidget:
        scene = Scene(focus=.69)
        scene.setFixedHeight(176)
        name = label(APP_NAME, kind="heading")
        name.setStyleSheet("color: #ffffff")
        words = QVBoxLayout(scene)
        words.setContentsMargins(20, 14, 20, 0)
        words.addWidget(name)
        words.addStretch()
        self.saved = QListWidget()
        self.saved.setItemDelegate(_ProfileDelegate(self.saved))
        self.saved.setMouseTracking(True)
        self.saved.currentItemChanged.connect(self._select)
        self.saved.itemDoubleClicked.connect(lambda _: self._connect())
        new = QPushButton("Kết nối mới", autoDefault=False)
        new.clicked.connect(self._new)
        self.remove = QPushButton("Xóa", autoDefault=False, flat=True)
        self.remove.clicked.connect(self._remove)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(16, 10, 16, 16)
        buttons.addWidget(new, 1)
        buttons.addWidget(self.remove)
        side = QWidget()
        side.setObjectName("side")
        side.setFixedWidth(296)
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        box = QVBoxLayout(side)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(scene)
        heading = label("Kết nối đã lưu", kind="title")
        heading.setContentsMargins(16, 14, 16, 8)
        box.addWidget(heading)
        box.addWidget(self.saved, 1)
        box.addLayout(buttons)
        return side

    def _build_form(self) -> QWidget:
        self.name = QLineEdit(placeholderText="ví dụ: EBS UAT")
        self.environment = QComboBox()
        self.environment.addItems(["DEV", "UAT", "PROD"])
        self.user = QLineEdit(placeholderText="ví dụ: apps")
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.save_password = QCheckBox(f"Lưu mật khẩu vào khóa hệ thống ({system.password_store_name()})")

        self.by_host = QPushButton("Host và port", checkable=True, autoDefault=False)
        self.by_tns = QPushButton("tnsnames.ora", checkable=True, autoDefault=False)
        group = QButtonGroup(self)
        modes = QHBoxLayout()
        modes.setSpacing(0)
        for button, side in ((self.by_host, "left"), (self.by_tns, "right")):
            button.setProperty("segment", side)
            group.addButton(button)
            modes.addWidget(button)
        modes.addStretch()

        self.host = QLineEdit(placeholderText="tên máy hoặc IP")
        self.port = QSpinBox(minimum=1, maximum=65535, value=1521)
        self.port.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.target_kind = QComboBox()
        self.target_kind.addItems(["Service name", "SID"])
        self.target = QLineEdit()
        target_field = Field("Service name", self.target)
        self.target_kind.currentTextChanged.connect(target_field.label.setText)
        host_page = QWidget()
        host_page.setLayout(grid_of(
            [(Field("Máy chủ", self.host), 3), (Field("Port", self.port), 1)],
            [(Field("Kiểu tên", self.target_kind), 1), (target_field, 2)],
        ))

        self.alias = QComboBox(editable=True)
        self.alias.currentTextChanged.connect(self._show_tns)
        self.tns_address = label()
        self.tns_note = label(tone="muted", kind="small")
        self.tns_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pick = QPushButton("Chọn file…", autoDefault=False)
        pick.clicked.connect(self._pick_tns)
        tns_page = QWidget()
        tns_box = grid_of([(Field("Tên TNS", self.alias), 1), (pick, 0)], [(self.tns_address, 1)], [(self.tns_note, 1)], spacing=6)
        tns_box.addStretch()
        tns_page.setLayout(tns_box)
        self.pages = QStackedWidget()
        for page in (host_page, tns_page):
            page.layout().setContentsMargins(0, 0, 0, 0)
            self.pages.addWidget(page)
        self.pages.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.by_tns.toggled.connect(self._switch_mode)

        self.role = QComboBox()
        self.role.addItems(["Normal", "SYSDBA", "SYSOPER"])
        self.driver = QComboBox()
        for key, text in _DRIVERS.items():
            self.driver.addItem(text, key)
        self.read_only = QCheckBox("Chỉ đọc: chặn INSERT/UPDATE/DELETE, DDL và PL/SQL")

        self.banner = Banner()
        self.client_button = QPushButton("Chọn thư mục Instant Client…", autoDefault=False)
        self.client_button.clicked.connect(self._pick_client)
        self.restart_button = QPushButton("Mở lại ứng dụng", autoDefault=False)
        self.restart_button.clicked.connect(lambda: self.done(self.RESTART))
        for button in (self.client_button, self.restart_button):
            self.banner.add_action(button)

        self.save_button = QPushButton("Lưu", autoDefault=False)
        self.save_button.clicked.connect(lambda: self._save())
        self.test_button = QPushButton("Kiểm tra kết nối", autoDefault=False)
        self.test_button.setToolTip("Đăng nhập thử rồi ngắt ngay, không lưu gì")
        self.test_button.clicked.connect(self._test)
        self.connect_button = QPushButton("Kết nối", default=True)
        self.connect_button.clicked.connect(self._connect)
        self.close_button = QPushButton("Đóng", autoDefault=False, flat=True)
        self.close_button.clicked.connect(self.reject)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self.save_button)
        actions.addWidget(self.test_button)
        actions.addStretch()
        actions.addWidget(self.close_button)
        actions.addWidget(self.connect_button)

        form = QWidget()
        box = QVBoxLayout(form)
        box.setContentsMargins(28, 20, 28, 20)
        box.setSpacing(12)
        box.addWidget(label("Kết nối Oracle", kind="heading"))
        box.addLayout(grid_of(
            [(Field("Tên gợi nhớ", self.name), 3), (Field("Môi trường", self.environment), 1)],
            [(Field("User", self.user), 1), (Field("Mật khẩu", self.password), 1)],
        ))
        box.addWidget(self.save_password)
        box.addLayout(modes)
        box.addWidget(self.pages)
        box.addLayout(grid_of([(Field("Vai trò", self.role), 1), (Field("Driver", self.driver), 2)]))
        box.addWidget(self.read_only)
        box.addStretch()
        box.addWidget(self.banner)
        box.addLayout(actions)
        return form

    # Danh sách đã lưu

    def _reload(self, select: str | None = None) -> None:
        select = select or self.workspace.settings.last_profile
        self.saved.blockSignals(True)
        self.saved.clear()
        chosen = None
        for profile in self.workspace.settings.profiles:
            item = QListWidgetItem(profile.title)
            item.setData(_ID, profile)
            item.setToolTip(address(profile))
            self.saved.addItem(item)
            if profile.id == select or chosen is None:
                chosen = item
        self.saved.blockSignals(False)
        if chosen:
            self.saved.setCurrentItem(chosen)
        else:
            self._new()
        self.remove.setEnabled(chosen is not None)

    def _find(self, profile_id: str) -> Profile | None:
        return next((p for p in self.workspace.settings.profiles if p.id == profile_id), None)

    def _select(self, item: QListWidgetItem | None, _previous=None) -> None:
        if item:
            self._show(item.data(_ID))

    def _new(self) -> None:
        self.saved.setCurrentItem(None)
        self._show(Profile())
        self.name.setFocus()

    def _show(self, profile: Profile) -> None:
        self._profile = profile
        self.name.setText(profile.name)
        self.user.setText(profile.user)
        (self.by_tns if profile.mode == "tns" else self.by_host).setChecked(True)
        self.host.setText(profile.host)
        self.port.setValue(profile.port)
        self.target_kind.setCurrentIndex(int(profile.use_sid))
        self.target.setText(profile.target)
        self.alias.setCurrentText(profile.tns_alias)
        self.role.setCurrentText(profile.role or "Normal")
        self.driver.setCurrentIndex(self.driver.findData(profile.driver))
        self.environment.setCurrentText(profile.environment)
        self.read_only.setChecked(profile.read_only)
        self.save_password.setChecked(profile.save_password)
        self.password.clear()
        self.banner.hide()
        if profile.save_password:
            try:
                self.password.setText(PasswordStore.get(profile))
            except Exception as error:
                self._say(f"Không đọc được khóa hệ thống: {error}", "warning")
        (self.password if profile.user and not self.password.text() else self.connect_button).setFocus()

    def _collect(self) -> Profile:
        return replace(
            self._profile, name=self.name.text().strip(), user=self.user.text().strip(),
            mode="tns" if self.by_tns.isChecked() else "basic", host=self.host.text().strip(),
            port=self.port.value(), use_sid=self.target_kind.currentIndex() == 1,
            target=self.target.text().strip(), tns_alias=self.alias.currentText().strip(),
            role="" if self.role.currentIndex() == 0 else self.role.currentText(),
            driver=self.driver.currentData(), environment=self.environment.currentText(),
            read_only=self.read_only.isChecked(), save_password=self.save_password.isChecked(),
        )

    def _save(self) -> Profile:
        old, profile = self._profile, self._collect()
        profiles = self.workspace.settings.profiles
        if self._find(profile.id):
            profiles[[p.id for p in profiles].index(profile.id)] = profile
        else:
            profiles.append(profile)
        self.workspace.settings.last_profile = profile.id
        problem = config.try_save(self.workspace.settings)
        saved = (problem, "warning") if problem else ("Đã lưu.", "success")
        try:
            if old.save_password and (not profile.save_password or old.user != profile.user):
                PasswordStore.delete(old)
            if profile.save_password and self.password.text():
                PasswordStore.set(profile, self.password.text())
        except Exception as error:
            saved = (f"Đã lưu kết nối nhưng không lưu được mật khẩu: {error}", "warning")
        password = self.password.text()
        self._profile = profile
        self._reload(profile.id)
        self.password.setText(password)
        self._say(*saved)
        return profile

    def _remove(self) -> None:
        from .dialogs import choose

        profile = self._find(self._profile.id)
        if profile and choose(self, "Xóa kết nối", f"Xóa kết nối “{profile.title}”?", ["Xóa"]) == 0:
            if profile.save_password:
                try:
                    PasswordStore.delete(profile)
                except Exception as error:
                    self._say(f"Không xóa được mật khẩu trong khóa hệ thống: {error}", "warning")
            self.workspace.settings.profiles.remove(profile)
            problem = config.try_save(self.workspace.settings)
            self._reload()
            if problem:
                self._say(problem, "warning")

    # tnsnames.ora

    def _load_tns(self) -> None:
        settings = self.workspace.settings
        if not settings.tns_file and (found := tns.candidate_files(config.config_dir())):
            settings.tns_file = str(found[0])
        self.alias.clear()
        if not settings.tns_file:
            self.tns_note.setText(f"Chưa có file tnsnames.ora. Chọn file, hoặc đặt sẵn ở {system.short_path(config.config_dir())}")
            return
        try:
            entries = tns.read_file(settings.tns_file)
        except OSError as error:
            self.tns_note.setText(f"Không đọc được file: {error.strerror}")
            return
        for entry in entries:
            self.alias.addItem(entry.alias, entry.summary)
        self.tns_note.setText(f"{len(entries)} tên trong {system.short_path(settings.tns_file)}")

    def _switch_mode(self, by_tns: bool) -> None:
        self.pages.setCurrentIndex(int(by_tns))
        # File chỉ có một tên thì chọn luôn; nhiều tên thì để người dùng tự chọn.
        if by_tns and not self.alias.currentText() and self.alias.count() == 1:
            self.alias.setCurrentIndex(0)
            self.alias.setEditText(self.alias.itemText(0))

    def _show_tns(self, alias: str) -> None:
        """Cho thấy tên đang chọn trỏ tới máy chủ nào, để không nối nhầm môi trường."""
        index = self.alias.findText(alias.strip(), Qt.MatchFlag.MatchFixedString)
        self.tns_address.setText(self.alias.itemData(index) if index >= 0 else "")

    def _pick_tns(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn tnsnames.ora", "", "tnsnames (*.ora);;Mọi file (*)")
        if path:
            self.workspace.settings.tns_file = path
            problem = config.try_save(self.workspace.settings)
            self._load_tns()
            if problem:
                self._say(problem, "warning")

    # Kết nối

    def _say(self, text: str, tone: str = "info", detail: str = "") -> None:
        self.banner.say(text, detail, tone)
        fit_height(self)

    def _offer(self, client: bool = False, restart: bool = False) -> None:
        self.client_button.setVisible(client)
        self.restart_button.setVisible(restart)
        fit_height(self)

    def _pick_client(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục Instant Client đã giải nén")
        if not folder:
            return
        if problem := check_instant_client(folder):
            self._say(problem, "error")
            return
        self.workspace.settings.instant_client = folder
        if problem := config.try_save(self.workspace.settings):
            self._say(problem, "error")
            return
        self._say("Đã chọn Instant Client. Mở lại ứng dụng để dùng.", "success")
        self._offer(restart=True)

    def _ready(self) -> bool:
        if not self._working and not self.password.text():
            self._say("Chưa nhập mật khẩu.", "warning")
            self.password.setFocus()
            return False
        return not self._working

    def _test(self) -> None:
        if self._ready():
            self._start(self.workspace.probe, self._collect(), self._tested, self.test_button)

    def _tested(self, probe: Probe) -> None:
        self._set_working(None)
        self._say("Kết nối thành công.", "success", (
            f"Database {probe.database} trên máy {probe.host}  ·  Oracle {probe.version}  ·  "
            f"user {probe.user}  ·  {probe.seconds:.1f} giây"
        ))
        self.connect_button.setFocus()

    def _connect(self) -> None:
        if not self._ready() or self.workspace.is_connected and not self._leave():
            return
        profile = self._collect()
        if profile.save_password or profile != self._find(profile.id):
            profile = self._save()
        self.workspace.settings.last_profile = profile.id
        config.try_save(self.workspace.settings)
        self._start(self.workspace.connect, profile, self.accept, self.connect_button)

    def _start(self, action, profile: Profile, done, button: QPushButton) -> None:
        """Gọi ``action`` của workspace trên luồng nền; ``button`` là nút vừa bấm."""
        self._offer()
        self.banner.hide()
        attempt = self._attempt = object()

        def unless_cancelled(handler):
            return lambda *result: handler(*result) if attempt is self._attempt else None

        try:
            action(profile, self.password.text(), unless_cancelled(done), unless_cancelled(self._failed), self)
        except (ValueError, OSError) as error:
            self._say(str(error), "error")
        else:
            self._set_working(button)

    def reject(self) -> None:
        """Nút Đóng và phím Esc. Đang chờ máy chủ thì chỉ thôi chờ, để còn sửa địa chỉ rồi thử lại."""
        if not self._working:
            super().reject()
            return
        self._attempt = None
        self.workspace.cancel_connect()
        self._set_working(None)
        self._say("Đã hủy.")

    def _set_working(self, button: QPushButton | None) -> None:
        """Khóa các nút trong lúc chờ máy chủ; None là đã có trả lời."""
        self._working = button is not None
        self.test_button.setText("Đang kiểm tra…" if button is self.test_button else "Kiểm tra kết nối")
        self.connect_button.setText("Đang kết nối…" if button is self.connect_button else "Kết nối")
        self.close_button.setText("Hủy" if self._working else "Đóng")
        for widget in (self.side, self.test_button, self.connect_button):
            widget.setEnabled(button is None)
        self.connect_button.setDefault(True)    # nút đang có con trỏ mà bị khóa thì Qt bỏ vai trò mặc định

    def _failed(self, error: Exception) -> None:
        self._set_working(None)
        message = str(error)
        code = error.code if isinstance(error, DbError) else ""
        needs_client = code in NEEDS_THICK
        # Instant Client vừa được chép vào trong lúc ứng dụng đang mở thì chỉ cần mở lại.
        ready = needs_client and bool(config.instant_client(self.workspace.settings))
        restart = isinstance(error, RestartNeeded) or ready
        hint = hint_for(message)
        self._say(hint or message, "error", message if hint else "")
        self._offer(client=(needs_client and not ready) or code == "DPI-1047", restart=restart)
        if code == "ORA-01017":
            self.password.setFocus()
            self.password.selectAll()
        else:
            self.connect_button.setFocus()
