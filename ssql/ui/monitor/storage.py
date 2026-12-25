"""Trang Tablespace và các hộp thoại thêm datafile, đổi cỡ, tự tăng cỡ, tạo tablespace.

Hộp thoại nào cũng hiện sẵn đúng câu lệnh sẽ chạy; chỉ khi người dùng bấm nút thì lệnh mới chạy.
"""

from __future__ import annotations

import re
from typing import Callable

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QValidator
from PyQt6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget

from ...core import admin, units
from ...db import monitor as source
from .. import theme
from ..dialogs import buttons, page
from ..table import CRITICAL, WARNING, Column, Row
from ..widgets import Badge, Field, fit_height, grid_of, label
from ..windows import stack
from .base import ListPage, button
from .details import Details

_GB = 1024      # MB
_SIZE = re.compile(r"\s*(\d+(?:[.,]\d+)?)\s*([mgt]?)b?\s*", re.I)


class SizeBox(QSpinBox):
    """Ô nhập dung lượng: gõ 500M, 10G hay 1,5T đều được. Giá trị tính bằng MB."""

    edited = pyqtSignal()       # đổi giá trị, hoặc đang gõ dở

    def __init__(self, value: int, most: int) -> None:
        super().__init__(minimum=1, maximum=max(1, most))
        self.setValue(value)
        self.valueChanged.connect(lambda _: self.edited.emit())
        self.lineEdit().textChanged.connect(lambda _: self.edited.emit())

    def trouble(self) -> str:
        """Chữ đang gõ không dùng được thì Qt lặng lẽ giữ giá trị cũ, nên phải nói ra."""
        if self.hasAcceptableInput():
            return ""
        return f"Dung lượng phải từ 1 MB tới {units.size(self.maximum() * units.MB)}, ví dụ 500M hoặc 10G."

    def textFromValue(self, value: int) -> str:
        return f"{value // _GB} GB" if value >= _GB and value % _GB == 0 else f"{value} MB"

    def valueFromText(self, text: str | None) -> int:
        match = _SIZE.fullmatch(text or "")
        if not match:
            return self.value()
        return round(float(match[1].replace(",", ".")) * {"g": _GB, "t": _GB * _GB}.get(match[2].lower(), 1))

    def validate(self, text: str | None, position: int):
        state = QValidator.State
        if _SIZE.fullmatch(text or "") and self.minimum() <= self.valueFromText(text) <= self.maximum():
            return state.Acceptable, text, position
        partial = re.fullmatch(r"[\d.,]*\s*[mgt]?b?\s*", text or "", re.I)
        return state.Intermediate if partial else state.Invalid, text, position

    def stepBy(self, steps: int) -> None:
        step = _GB if self.value() + (steps < 0 and -1) >= _GB else 100
        self.setValue(self.value() + steps * step)


class CommandDialog(QDialog):
    """Soạn một lệnh quản trị và thấy trước câu lệnh."""

    def __init__(self, monitor, title: str, accept: str) -> None:
        super().__init__(monitor)
        self.setMinimumWidth(600)
        self.monitor = monitor
        self.generation = monitor.generation
        self._touched = False       # vừa mở ra mà đã báo đỏ thì giống như người dùng làm sai
        profile = monitor.workspace.profile
        badge = Badge()
        badge.show_kind(profile.environment)
        where = QHBoxLayout()
        where.addWidget(badge)
        where.addWidget(label(f"{monitor.workspace.user}@{profile.title}   {monitor.place}", "muted"), 1)
        box = page(self, title)
        box.addLayout(where)
        self.form = QVBoxLayout()
        self.form.setSpacing(10)
        box.addLayout(self.form)
        self.note = label(tone="muted", kind="small")
        self.note.setWordWrap(True)
        box.addWidget(self.note)
        box.addWidget(label("Lệnh sẽ chạy", kind="title"))
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setFont(theme.monospace(10))
        self.preview.setFixedHeight(82)
        box.addWidget(self.preview)
        self.problem = label(tone="error")
        self.problem.setWordWrap(True)
        box.addWidget(self.problem)
        row = buttons(self, accept)
        self.accept_button = next(b for b in row.buttons() if row.buttonRole(b) == QDialogButtonBox.ButtonRole.AcceptRole)
        box.addWidget(row)

    def statement(self) -> str:
        raise NotImplementedError

    def trouble(self) -> str:
        """Lý do chưa chạy được; rỗng nếu mọi ô đều ổn."""
        return ""

    def update_preview(self) -> None:
        trouble = self.trouble()
        self.problem.setText(trouble)
        theme.set_tone(self.problem, "error" if self._touched else "muted")
        self._touched = True
        self.problem.setVisible(bool(trouble))
        self.preview.setPlainText("" if trouble else self.statement() + ";")
        self.accept_button.setEnabled(not trouble)

    def ready(self) -> None:
        """Gọi khi lớp con đã dựng xong các ô."""
        self.update_preview()
        fit_height(self)


class GrowthFields(QWidget):
    """Tự tăng cỡ: có hay không, mỗi lần bao nhiêu, tới đâu."""

    def __init__(self, changed, largest: int, grow: bool = True, step: int = 100, limit: int | None = None) -> None:
        super().__init__()
        self.grow = QCheckBox("Tự tăng cỡ khi đầy")
        self.grow.setChecked(grow)
        self.step = SizeBox(step, largest)
        self.limit = SizeBox(limit or largest, largest)
        self.unlimited = QCheckBox(f"Tới mức tối đa của một file ({units.size(largest * units.MB)})")
        self.unlimited.setChecked(limit is None or limit >= largest)
        self._step_field, self._limit_field = Field("Mỗi lần tăng", self.step), Field("Cỡ tối đa", self.limit)
        self.setLayout(grid_of([(self.grow, 1), (self.unlimited, 1)], [(self._step_field, 1), (self._limit_field, 1)]))
        self.layout().setContentsMargins(0, 0, 0, 0)

        def update() -> None:
            self.unlimited.setEnabled(self.grow.isChecked())
            self._step_field.setEnabled(self.grow.isChecked())
            self._limit_field.setEnabled(self.grow.isChecked() and not self.unlimited.isChecked())
            changed()

        for box in (self.grow, self.unlimited):
            box.toggled.connect(lambda _: update())
        for box in (self.step, self.limit):
            box.edited.connect(changed)
        self._step_field.setEnabled(grow)
        self._limit_field.setEnabled(grow and not self.unlimited.isChecked())
        self.unlimited.setEnabled(grow)

    def values(self) -> tuple[bool, int, int | None]:
        return self.grow.isChecked(), self.step.value(), None if self.unlimited.isChecked() else self.limit.value()

    def trouble(self, size: int) -> str:
        grow, _, limit = self.values()
        if not grow:
            return ""
        if problem := self.step.trouble() or limit is not None and self.limit.trouble():
            return problem
        return "Cỡ tối đa phải lớn hơn cỡ của file." if limit is not None and limit < size else ""


class NewFileDialog(CommandDialog):
    """Thêm datafile vào một tablespace; ``space`` là None thì tạo tablespace mới."""

    def __init__(self, monitor, space: Row | None, existing: list[str], facts: Row) -> None:
        super().__init__(monitor, "Tạo tablespace" if space is None else
                         f"Thêm {'tempfile' if space['contents'] == 'TEMPORARY' else 'datafile'} vào {space['name']}",
                         "Tạo tablespace" if space is None else "Thêm file")
        self._space, self._existing, self._facts = space, existing, facts
        self._temporary = space is not None and space["contents"] == "TEMPORARY"
        self.name = space["name"] if space else ""
        settings = facts["settings"]
        self._managed = settings.get("db_create_file_dest") or ""
        block = space["block_size"] if space else int(settings.get("db_block_size") or 8192)
        largest = admin.largest_file(block)
        self.tablespace = QLineEdit(placeholderText="ví dụ APPS_TS_MOI")
        if space is None:
            self.form.addWidget(Field("Tên tablespace", self.tablespace))
        self.path = QLineEdit("" if self._managed or space is None else admin.next_file_name(space["name"], existing))
        self.path.setPlaceholderText(f"để trống thì Oracle tự đặt tên trong {self._managed}" if self._managed else "/u01/oradata/…/ten_file.dbf hoặc +DATA")
        self.form.addWidget(Field("File trên máy chủ", self.path))
        self.size = SizeBox(min(_GB, largest), largest)
        self.form.addWidget(Field("Cỡ ban đầu", self.size))
        self.growth = GrowthFields(self.update_preview, largest)
        self.form.addWidget(self.growth)
        self.tablespace.textChanged.connect(self._name_changed)
        self.path.textChanged.connect(lambda _: self.update_preview())
        self.size.edited.connect(self.update_preview)
        (self.tablespace if space is None else self.path).setFocus()
        self.ready()

    def _name_changed(self) -> None:
        """Gợi ý luôn file cho tablespace mới, đặt cạnh các file đang có."""
        self.name = self.tablespace.text().strip().upper()
        if self._existing and not self._managed and not self.path.isModified():
            name = self.name.lower()
            first = self._existing[-1]
            folder = first.split("/")[0] if first.startswith("+") else re.sub(r"[^/\\]*$", "", first)
            self.path.setText(folder if first.startswith("+") or not name else f"{folder}{name}01.dbf")
        self.update_preview()

    def update_preview(self) -> None:
        super().update_preview()
        self.note.setText(self._remark())

    def _remark(self) -> str:
        count, most = self._facts["count"], self._facts["settings"].get("db_files")
        parts = [f"Database đang có {count} / {most} datafile."] if most and not self._temporary else []
        group = re.match(r"\+([\w$#]+)", self.path.text().strip() or self._managed)
        if group:
            row = next((g for g in self._facts["groups"] if g["name"] == group[1].upper()), None)
            if row:
                parts.append(f"Nhóm đĩa {row['name']} còn {units.size((row['usable_file_mb'] or 0) * units.MB)}.")
        else:
            parts.append("Oracle không cho biết ổ đĩa của máy chủ còn bao nhiêu chỗ, hãy chắc là còn đủ.")
        return " ".join(parts)

    def trouble(self) -> str:
        path = self.path.text().strip()
        if self._space is None and not re.fullmatch(r"[A-Z][A-Z0-9_$#]{0,29}", self.name):
            return "Nhập tên tablespace: bắt đầu bằng chữ, chỉ gồm chữ không dấu, số và dấu gạch dưới." if self.name else "Nhập tên tablespace."
        if not path and not self._managed:
            return "Nhập đường dẫn của file trên máy chủ."
        if path and not re.match(r"/|\+|[A-Za-z]:\\", path):
            return "Cần đường dẫn đầy đủ trên máy chủ, ví dụ /u01/oradata/UAT/ten_file.dbf."
        if path.endswith("/"):
            return "Đường dẫn này mới có thư mục, chưa có tên file."
        if path in self._existing:
            return "Database đang dùng một file tên này rồi."
        most = self._facts["settings"].get("db_files")
        if most and self._facts["count"] >= int(most) and not self._temporary:
            return f"Database đã dùng hết {most} datafile (tham số db_files)."
        return self.size.trouble() or self.growth.trouble(self.size.value())

    def statement(self) -> str:
        spec = admin.FileSpec(self.path.text().strip(), self.size.value(), *self.growth.values())
        if self._space is None:
            return admin.create_tablespace(self.name, spec)
        return admin.add_file(self.name, spec, self._temporary)


class ResizeDialog(CommandDialog):
    def __init__(self, monitor, space: Row, file: Row) -> None:
        super().__init__(monitor, "Đổi cỡ file", "Đổi cỡ")
        self._file, self._temporary = file, space["contents"] == "TEMPORARY"
        self._now = file["bytes"] // units.MB
        largest = admin.largest_file(space["block_size"], space["bigfile"] == "YES")
        name = label(file["file_name"])
        name.setWordWrap(True)
        self.form.addWidget(name)
        self.size = SizeBox(self._now, largest)
        self.form.addWidget(Field("Cỡ mới", self.size))
        used = f", đang chứa {units.size(file['used'])}" if file["used"] is not None else ""
        self.note.setText(f"Hiện là {units.size(file['bytes'])}{used}. Thu nhỏ chỉ được tới chỗ cuối cùng còn dữ liệu, "
                          "nên có khi còn trống nhiều mà vẫn không thu được.")
        self.size.edited.connect(self.update_preview)
        self.size.setFocus()
        self.size.selectAll()
        self.ready()

    def trouble(self) -> str:
        if problem := self.size.trouble():
            return problem
        if self.size.value() == self._now:
            return "Chọn cỡ khác với cỡ hiện tại."
        if self._file["used"] is not None and self.size.value() * units.MB < self._file["used"]:
            return "Cỡ mới nhỏ hơn phần đang chứa dữ liệu."
        return ""

    def statement(self) -> str:
        return admin.resize_file(self._file["file_name"], self.size.value(), self._temporary)


class GrowthDialog(CommandDialog):
    def __init__(self, monitor, space: Row, file: Row) -> None:
        super().__init__(monitor, "Tự tăng cỡ", "Áp dụng")
        self._file, self._temporary = file, space["contents"] == "TEMPORARY"
        largest = admin.largest_file(space["block_size"], space["bigfile"] == "YES")
        grows = file["autoextensible"] == "YES"
        step = max(1, (file["increment_by"] or 0) * space["block_size"] // units.MB) if grows else 100
        name = label(file["file_name"])
        name.setWordWrap(True)
        self.form.addWidget(name)
        self.growth = GrowthFields(self.update_preview, largest, grows, min(step, largest),
                                   file["maxbytes"] // units.MB if grows and file["maxbytes"] else None)
        self.form.addWidget(self.growth)
        self.note.setText(f"Hiện là {units.size(file['bytes'])}.")
        self.ready()

    def trouble(self) -> str:
        return self.growth.trouble(self._file["bytes"] // units.MB)

    def statement(self) -> str:
        return admin.change_growth(self._file["file_name"], *self.growth.values(), self._temporary)


class TablespacePage(ListPage):
    name, title, icon = "tablespaces", "Tablespace", "table"
    columns = [
        Column("name", "Tablespace"), Column("most_pct", "Đã dùng so với cỡ tối đa", "percent", "Tính cả phần file còn tự tăng được"),
        Column("used", "Đang chứa", "size"), Column("bytes", "Cỡ các file", "size"), Column("most", "Cỡ tối đa", "size"),
        Column("free", "Còn trống trong file", "size"), Column("used_pct", "Đã dùng so với cỡ file", "progress"),
        Column("files", "Số file", "integer"), Column("contents", "Loại"), Column("status", "Tình trạng"), Column("bigfile", "Bigfile"),
    ]
    key = ("name",)
    sort = ("most_pct", True)

    def __init__(self, monitor) -> None:
        self._facts: Row = {"settings": {}, "count": 0, "groups": []}
        self._wanted: str | None = None
        self._grown: tuple[str, list[str]] | None = None    # (tablespace vừa được thêm file, các file cũ của nó)
        self._asking = False
        super().__init__(monitor)
        self.table.chosen.connect(self._chosen)
        self.table.more_actions = lambda menu, row: self._add_actions(menu, [self.add_button])
        self.files.more_actions = lambda menu, row: self._add_actions(menu, [self.resize_button, self.growth_button])
        self.files.chosen.connect(lambda _: self.show_state())
        self.files.counted.connect(self._select_new_file)
        self.show_state()

    def commands(self) -> list[QWidget]:
        self.create_button = button("Tạo tablespace…", self.create_tablespace)
        self.add_button = button("Thêm datafile…", self.add_file)
        return [self.create_button, self.add_button]

    def body(self) -> QWidget:
        self.details = Details(self.monitor)
        self.files = self.details.add_table(
            "Các file", [Column("file_name", "File", "path"), Column("bytes", "Cỡ", "size"), Column("used", "Đang chứa", "size"),
                         Column("used_pct", "Đã dùng", "progress"), Column("grows", "Tự tăng"), Column("most", "Tối đa", "size"),
                         Column("online_status", "Tình trạng"), Column("file_id", "Số file")],
            "", ("name",), key=("file_id",), sort=("file_id", False), live=True,
            read=lambda row: lambda connection: source.tablespace_files(connection, row["name"], row["contents"] == "TEMPORARY"))
        self.details.add_table(
            "Đối tượng lớn nhất", [Column("owner", "Schema"), Column("segment_name", "Tên"), Column("partition_name", "Partition"),
                                   Column("segment_type", "Loại"), Column("bytes", "Cỡ", "size"), Column("extents", "Số extent", "integer")],
            source.BIG_SEGMENTS, ("name",), key=("owner", "segment_name", "partition_name", "segment_type"), sort=("bytes", True))
        self.resize_button = button("Đổi cỡ file…", lambda: self._edit_file(ResizeDialog, "Đã đổi cỡ file."))
        self.growth_button = button("Tự tăng cỡ…", lambda: self._edit_file(GrowthDialog, "Đã đổi cách tự tăng cỡ."))
        corner = QWidget(objectName="corner")       # nút thấp hơn, vừa chiều cao của hàng tab
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 3, 4, 3)
        row.addWidget(self.resize_button)
        row.addWidget(self.growth_button)
        self.details.setCornerWidget(corner)
        return stack((self.table, 380), (self.details, 240))

    def mark(self, row: Row) -> tuple | None:
        if row["status"] != "ONLINE":
            return "ban" if row["status"] == "OFFLINE" else "lock", "muted", True
        if row["calm"] or (row["most_pct"] or 0) < WARNING:
            return "ring", "muted", False
        return "warning", "error" if row["most_pct"] >= CRITICAL else "warning", False

    def job(self):
        def read(connection) -> Row:
            return {
                "spaces": source.tablespaces(connection), "settings": source.pairs(connection, source.FILE_SETTINGS),
                "count": source.one(connection, source.FILE_COUNT).get("total") or 0, "groups": source.disk_groups(connection),
            }

        return read

    def fill(self, data: Row) -> None:
        self._facts = data
        super().fill(data["spaces"])
        self._select_wanted()

    def look_for(self, name: str) -> None:
        self._wanted = name
        self.search.clear()
        self._select_wanted()

    def _select_wanted(self) -> None:
        if self._wanted and self.table.select(lambda row: row["name"] == self._wanted):
            self._wanted = None

    def _select_new_file(self) -> None:
        name, known = self._grown or ("", [])
        if name and (self.table.current() or {}).get("name") == name and self.files.select(lambda row: row["file_name"] not in known):
            self._grown = None

    def _chosen(self, row: Row | None) -> None:
        self.details.look_at(row)
        self.show_state()

    def show_state(self) -> None:
        """Nút nào dùng được, và vì sao không."""
        monitor, space = self.monitor, self.table.current()
        common = ("Kết nối này đang ở chế độ chỉ đọc." if monitor.workspace.read_only else
                  "Đang chạy một lệnh khác." if monitor.running else "")
        lacks = lambda privilege: f"User {monitor.workspace.user} không có quyền {privilege}." if monitor.lacks(privilege) else ""
        no_space = "" if space else "Chọn một tablespace trước."
        whole = "Tablespace bigfile chỉ có một file. Hãy đổi cỡ file đang có." if space and space["bigfile"] == "YES" else ""
        file = self.files.current()
        no_file = "Chọn một file trước." if not file else "File này đang offline." if file["bytes"] is None else ""
        asking = "Đang đọc danh sách file…" if self._asking else ""
        self.add_button.setText("Thêm tempfile…" if space and space["contents"] == "TEMPORARY" else "Thêm datafile…")
        for made, reason in (
            (self.create_button, common or asking or lacks("CREATE TABLESPACE")),
            (self.add_button, common or asking or no_space or whole or lacks("ALTER TABLESPACE")),
            (self.resize_button, common or no_file or lacks("ALTER DATABASE")),
            (self.growth_button, common or no_file or lacks("ALTER DATABASE")),
        ):
            made.setEnabled(not reason)
            made.setToolTip(reason)

    def _add_actions(self, menu, made: list) -> None:
        for source_button in made:
            menu.addAction(source_button.text(), source_button.click).setEnabled(source_button.isEnabled())

    # Lệnh

    def create_tablespace(self) -> None:
        self._with_files("SYSTEM", False, lambda names: self._add(None, names, "Đã tạo tablespace."))

    def add_file(self) -> None:
        space = self.table.current()
        self._with_files(space["name"], space["contents"] == "TEMPORARY",
                         lambda names: self._add(space, names, f"Đã thêm file vào {space['name']}."))

    def _add(self, space: Row | None, names: list[str], finished: str) -> None:
        """Chạy xong thì chọn sẵn tablespace hoặc file vừa có thêm."""
        dialog = NewFileDialog(self.monitor, space, names, self._facts)

        def succeeded() -> None:
            if space:
                self._grown = dialog.name, names
            else:
                self.look_for(dialog.name)

        self._run(dialog, finished, succeeded)

    def _with_files(self, name: str, temporary: bool, then) -> None:
        """Đọc lại danh sách file ngay trước khi soạn lệnh, để gợi ý tên không trùng."""
        def finish(act) -> None:
            self._asking = False
            self.show_state()
            act()

        self._asking = self.monitor.ask(
            lambda connection: [row["file_name"] for row in source.tablespace_files(connection, name, temporary)],
            lambda names: finish(lambda: then(names)), self, lambda error: finish(lambda: self.monitor.show_failure(error)))
        self.show_state()

    def _edit_file(self, kind: type[CommandDialog], finished: str) -> None:
        self._run(kind(self.monitor, self.table.current(), self.files.current()), finished)

    def _run(self, dialog: CommandDialog, finished: str, succeeded: Callable[[], None] = lambda: None) -> None:
        monitor, agreed = self.monitor, dialog.exec()
        title, generation = dialog.windowTitle(), dialog.generation
        sql = dialog.statement() if agreed and not dialog.trouble() else ""
        dialog.deleteLater()
        if sql:
            monitor.run_command(title, sql, finished, generation, succeeded)
