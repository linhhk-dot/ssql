"""Lưới kết quả: tải dần, xem dọc, sao chép, xuất file."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QMenu, QTableView,
    QToolButton, QVBoxLayout, QWidget,
)

from ..core import export
from ..db.executor import RowSet
from ..db.session import Session, run_async
from . import icons, theme
from .dialogs import TextDialog, choose, show_error
from .widgets import label

_MAX_DISPLAY = 300
_MAX_VIEW = 1_000_000   # ký tự hoặc byte; ô chữ của Qt đứng khá lâu với giá trị lớn hơn
_FETCH_ALL_CHUNK = 5000
_NUMERIC = {"NUMBER", "BINARY_DOUBLE", "BINARY_FLOAT", "BINARY_INTEGER"}


class ResultModel(QAbstractTableModel):
    """Bảng kết quả; ``record`` khác None nghĩa là đang xem dọc một bản ghi."""

    more_wanted = pyqtSignal()

    def __init__(self, rowset: RowSet) -> None:
        super().__init__()
        self.rowset = rowset
        self.record: int | None = None

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self.rowset.rows if self.record is None else self.rowset.columns)

    def columnCount(self, parent=QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self.rowset.columns) if self.record is None else 1

    def locate(self, index: QModelIndex) -> tuple[int, int]:
        """(dòng, cột) trong dữ liệu gốc."""
        return (index.row(), index.column()) if self.record is None else (self.record, index.row())

    def value(self, index: QModelIndex):
        row, column = self.locate(index)
        return self.rowset.rows[row][column]

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not self.rowset.rows:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return export.preview(self.value(index), _MAX_DISPLAY)
        if role == Qt.ItemDataRole.BackgroundRole and self.value(index) is None:
            return QColor(theme.current().null_cell)
        if role == Qt.ItemDataRole.TextAlignmentRole and self.record is None:
            if self.rowset.columns[index.column()][1] in _NUMERIC:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        names_across = (orientation == Qt.Orientation.Horizontal) == (self.record is None)
        if role == Qt.ItemDataRole.ToolTipRole and names_across:
            return self.rowset.columns[section][1]
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if names_across:
            return self.rowset.columns[section][0]
        return str(section + 1) if self.record is None else f"Dòng {self.record + 1}"

    def canFetchMore(self, parent=QModelIndex()) -> bool:
        return not parent.isValid() and self.record is None and self.rowset.has_more

    def fetchMore(self, parent=QModelIndex()) -> None:
        self.more_wanted.emit()

    def append(self, rows: list[tuple], has_more: bool) -> None:
        if rows and self.record is None:
            first = len(self.rowset.rows)
            self.beginInsertRows(QModelIndex(), first, first + len(rows) - 1)
            self.rowset.add(rows, has_more)
            self.endInsertRows()
        else:
            self.rowset.add(rows, has_more)

    def show_record(self, record: int | None) -> None:
        self.beginResetModel()
        self.record = record
        self.endResetModel()


class ResultGrid(QWidget):
    message = pyqtSignal(str)
    state_changed = pyqtSignal()        # bắt đầu hoặc xong việc tải

    def __init__(self, rowset: RowSet, session: Session, *, page: int, elapsed: float = 0.0,
                 sql: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self.model = ResultModel(rowset)
        self._page = page
        self._elapsed = elapsed
        self._sql = sql
        self._fetching = False
        self._exporting = False
        self._load_all_then = None      # việc cần làm sau khi tải hết
        self._stop_requested = False

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.verticalHeader().setMinimumWidth(38)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.doubleClicked.connect(self._open_value)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.model.more_wanted.connect(lambda: self.load_more())
        copy = QAction("Sao chép", self, shortcut=QKeySequence.StandardKey.Copy)
        copy.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        copy.triggered.connect(lambda: self.copy())
        self.addAction(copy)

        self.more = self._button("more", "Tải thêm", "Tải thêm một trang", self.load_more)
        self.all = self._button("all", "Tải hết", "Tải toàn bộ dòng còn lại", self.load_all)
        self.vertical = self._button("record", "Xem dọc", "Xem từng bản ghi theo chiều dọc", None, checkable=True)
        self.vertical.toggled.connect(self._toggle_record)
        self.previous = self._button("left", "", "Bản ghi trước", lambda: self._step(-1))
        self.next = self._button("right", "", "Bản ghi sau", lambda: self._step(1))
        self.save = self._button("export", "Xuất", "Xuất ra CSV hoặc Excel", self.export)
        self.status = label(tone="muted", kind="small")
        bar = QHBoxLayout()
        bar.setContentsMargins(4, 4, 10, 2)
        bar.setSpacing(2)
        for button in (self.more, self.all, self.save, self.vertical, self.previous, self.next):
            bar.addWidget(button)
        bar.addStretch()
        bar.addWidget(self.status)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.table, 1)
        layout.addLayout(bar)
        self.previous.hide()
        self.next.hide()
        self._fit_columns()
        self._refresh()

    def _button(self, icon: str, text: str, tip: str, action, checkable: bool = False) -> QToolButton:
        button = QToolButton(text=text, toolTip=tip, checkable=checkable)
        button.setIcon(icons.icon(icon))
        if text:
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        if action:
            button.clicked.connect(lambda: action())
        return button

    def _fit_columns(self) -> None:
        """Độ rộng cột theo tên cột và vài chục dòng đầu."""
        metrics = self.table.fontMetrics()
        rows = self.model.rowset.rows[:50]
        for index, (name, _) in enumerate(self.model.rowset.columns):
            texts = [name, *(export.preview(row[index], 60) for row in rows)]
            width = max(metrics.horizontalAdvance(text) for text in texts) + 22
            self.table.setColumnWidth(index, max(52, min(width, 340)))

    def _refresh(self) -> None:
        rowset = self.model.rowset
        count = f"{len(rowset.rows):,}".replace(",", ".")
        parts = [f"{count} dòng" + (", còn nữa" if rowset.has_more else "")]
        if self._fetching:
            parts.append("đang tải…")
        if self._exporting:
            parts.append("đang xuất…")
        if self._elapsed:
            parts.append(f"{self._elapsed:.3f} giây")
        self.status.setText("  ·  ".join(parts))
        for button in (self.more, self.all):
            button.setEnabled(rowset.has_more and not self._fetching and self.session.alive)
        self.save.setEnabled(bool(rowset.columns) and not self._exporting)
        self.state_changed.emit()

    # Tải dữ liệu

    def load_more(self, count: int | None = None) -> None:
        rowset = self.model.rowset
        if self._fetching or not rowset.has_more or not self.session.alive:
            return
        self._fetching = True
        self.session.submit(lambda _: rowset.read(count or self._page), self._loaded, self._failed, self)
        self._refresh()     # sau khi gửi, để nút Dừng thấy phiên đang bận

    def load_all(self, then=None) -> None:
        self._load_all_then = then or (lambda: None)
        self._stop_requested = False
        self.load_more(_FETCH_ALL_CHUNK)

    def stop(self) -> None:
        self._stop_requested = True

    def _loaded(self, page: tuple[list[tuple], bool]) -> None:
        self._fetching = False
        self.model.append(*page)
        if self._load_all_then:
            if self._stop_requested:
                self._load_all_then = None
            elif self.model.rowset.has_more:
                self.load_more(_FETCH_ALL_CHUNK)
            else:
                action, self._load_all_then = self._load_all_then, None
                action()
        self._refresh()

    def _failed(self, error: Exception) -> None:
        self._fetching = False
        self._load_all_then = None
        self.model.rowset.has_more = False      # con trỏ đã đóng, không đọc tiếp được
        self._refresh()
        self.message.emit(str(error))

    def release(self) -> None:
        """Đóng con trỏ trên máy chủ khi không cần lưới này nữa."""
        rowset = self.model.rowset
        if rowset.has_more and self.session.alive:
            self.session.submit(lambda _: rowset.close())

    # Xem dọc

    def _toggle_record(self, on: bool) -> None:
        if on and not self.model.rowset.rows:
            self.vertical.setChecked(False)
            return
        current = self.table.currentIndex()
        column = 0
        if current.isValid():
            row, column = self.model.locate(current)
        else:
            row = 0
        self.model.show_record(row if on else None)
        self.previous.setVisible(on)
        self.next.setVisible(on)
        if on:
            self.table.setColumnWidth(0, 520)
            self.table.setCurrentIndex(self.model.index(column, 0))
        else:
            self._fit_columns()
            self.table.setCurrentIndex(self.model.index(row, column))

    def _step(self, delta: int) -> None:
        target = (self.model.record or 0) + delta
        if target >= len(self.model.rowset.rows) and self.model.rowset.has_more:
            self.load_more()
        elif 0 <= target < len(self.model.rowset.rows):
            row = self.table.currentIndex().row()
            self.model.show_record(target)
            self.table.setCurrentIndex(self.model.index(max(0, row), 0))

    # Sao chép và xuất

    def _selected(self) -> tuple[list[int], list[int]]:
        """(các dòng, các cột) đang chọn. Đi theo vùng chọn: chọn hết một bảng lớn là hàng triệu ô."""
        rows: set[int] = set()
        columns: set[int] = set()
        for area in self.table.selectionModel().selection():
            rows.update(range(area.top(), area.bottom() + 1))
            columns.update(range(area.left(), area.right() + 1))
        if self.model.record is not None and rows:      # xem dọc: mỗi dòng trên màn hình là một cột
            return [self.model.record], sorted(rows)
        return sorted(rows), sorted(columns)

    def copy(self, header: bool = False) -> None:
        rows, columns = self._selected()
        if rows:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                data = [[self.model.rowset.rows[row][column] for column in columns] for row in rows]
                names = [self.model.rowset.columns[column][0] for column in columns]
                QApplication.clipboard().setText(export.to_tsv(data, names if header else None))
            finally:
                QApplication.restoreOverrideCursor()

    def copy_in_list(self) -> None:
        rows, columns = self._selected()
        if rows:
            values = (export.sql_literal(self.model.rowset.rows[row][columns[0]]) for row in rows)
            QApplication.clipboard().setText("(" + ", ".join(dict.fromkeys(values)) + ")")

    def _context_menu(self, point) -> None:
        menu = QMenu(self)
        menu.addAction("Sao chép\tCtrl+C", lambda: self.copy())
        menu.addAction("Sao chép kèm tên cột", lambda: self.copy(header=True))
        menu.addAction("Sao chép thành danh sách IN (…)", self.copy_in_list)
        menu.addSeparator()
        menu.addAction("Xem giá trị", lambda: self._open_value(self.table.currentIndex()))
        menu.addAction("Xuất ra file…", self.export).setEnabled(self.save.isEnabled())
        menu.exec(self.table.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _open_value(self, index: QModelIndex) -> None:
        if index.isValid():
            _, column = self.model.locate(index)
            value = self.model.value(index)
            size = len(value) if isinstance(value, (str, bytes, bytearray)) else 0
            text = export.format_value(value[:_MAX_VIEW] if size > _MAX_VIEW else value)
            if size > _MAX_VIEW:
                text += f"\n\n… mới hiện {_MAX_VIEW:,} trên {size:,}. Xuất ra file CSV để có đủ.".replace(",", ".")
            TextDialog(self.model.rowset.columns[column][0], text, self).show()

    def export(self) -> None:
        if self.model.rowset.has_more:
            loaded = len(self.model.rowset.rows)
            answer = choose(
                self, "Xuất kết quả", f"Mới tải {loaded} dòng, máy chủ còn dữ liệu.",
                ["Tải hết rồi xuất", f"Chỉ xuất {loaded} dòng"],
            )
            if answer < 0:
                return
            if answer == 0:
                self.load_all(self._export_loaded)
                return
        self._export_loaded()

    def _export_loaded(self) -> None:
        path, chosen = QFileDialog.getSaveFileName(
            self, "Xuất kết quả", str(Path.home() / "ket_qua.xlsx"), "Excel (*.xlsx);;CSV (*.csv)"
        )
        if not path:
            return
        if not Path(path).suffix:
            path += ".csv" if "csv" in chosen else ".xlsx"
        self.export_to(path)

    def export_to(self, path: str) -> None:
        """Ghi file trên luồng nền: vài trăm nghìn dòng có thể mất cả phút."""
        names = [name for name, _ in self.model.rowset.columns]
        rows, sql = list(self.model.rowset.rows), self._sql

        def finished() -> None:
            self._exporting = False
            self._refresh()

        def done(count: int) -> None:
            finished()
            self.message.emit(f"Đã xuất {count} dòng ra {path}")

        def failed(error: Exception) -> None:
            finished()
            show_error(self, "Không xuất được", error)

        self._exporting = True
        self._refresh()
        run_async(lambda: export.write_file(path, names, rows, sql), done, failed, self)
