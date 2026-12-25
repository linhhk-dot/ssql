"""Bảng số liệu dùng trong phần giám sát: sắp xếp, lọc, sao chép, xuất file.

Tải lại thì dòng đang chọn, chỗ đang cuộn và cách sắp xếp vẫn giữ nguyên. Dòng đang chọn mà vừa
thấy đó rồi nhảy đi chỗ khác thì bảng cuộn theo.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSortFilterProxyModel, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QMenu, QStyle, QStyledItemDelegate, QTableView, QWidget,
)

from ..core import export, units
from . import icons, theme
from .dialogs import TextDialog, show_error

Row = dict[str, Any]
_RAW = Qt.ItemDataRole.UserRole
_MEASURED = 200                 # số dòng đầu dùng để đo bề rộng cột
WARNING, CRITICAL = 85, 95      # phần trăm


@dataclass(frozen=True)
class Column:
    key: str
    title: str
    kind: str = "text"      # text, path, integer, decimal, size, speed, seconds, ms, date, percent, progress
    tip: str = ""


_SHOWN: dict[str, Callable[[Any], str]] = {
    "integer": units.number,
    "decimal": lambda value: units.number(value, 2),
    "size": units.size,
    "speed": lambda value: f"{units.size(value)}/s",
    "seconds": units.duration,
    "ms": lambda value: f"{units.number(value, 2 if value < 10 else 1 if value < 100 else 0)} ms",
    "percent": lambda value: f"{units.number(value, 1)}%",
    "progress": lambda value: f"{units.number(value, 1)}%",
}
_BARS = ("percent", "progress")
_NUMBERS = _SHOWN.keys() - {*_BARS}


def shown(value: Any, kind: str) -> str:
    if value is None:
        return ""
    if kind in _SHOWN and isinstance(value, (int, float)):
        return _SHOWN[kind](value)
    return export.format_value(value)


def one_line(value: Any, kind: str) -> str:
    """Chữ hiện trong một ô: xuống dòng và khoảng trắng liền nhau rút còn một dấu cách."""
    return " ".join(shown(value, kind)[:1000].split())[:300]


def severity(percent: float) -> str:
    return "error" if percent >= CRITICAL else "warning" if percent >= WARNING else "accent"


class _Model(QAbstractTableModel):
    def __init__(self, columns: list[Column], key: tuple[str, ...], mark: Callable[[Row], tuple | None] | None) -> None:
        super().__init__()
        self.columns, self._fields, self._mark = columns, key, mark
        self.rows: list[Row] = []
        self._keys: list[tuple] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, column = self.rows[index.row()], self.columns[index.column()]
        value = row.get(column.key)
        if role == Qt.ItemDataRole.DisplayRole:
            return one_line(value, column.kind)
        if role == Qt.ItemDataRole.TextAlignmentRole and column.kind in _NUMBERS:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role in (Qt.ItemDataRole.DecorationRole, Qt.ItemDataRole.ForegroundRole) and self._mark:
            icon, tone, faded = self._mark(row) or ("", "", False)
            if role == Qt.ItemDataRole.ForegroundRole:
                return QColor(theme.color("muted")) if faded else None
            return icons.icon(icon, tone) if icon and index.column() == 0 else None
        if role == Qt.ItemDataRole.ToolTipRole and isinstance(value, str) and len(value) > 30:
            return value[:1000]
        return None

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.columns[section].title
            if role == Qt.ItemDataRole.ToolTipRole:
                return self.columns[section].tip or None
            if role == Qt.ItemDataRole.TextAlignmentRole and self.columns[section].kind in _NUMBERS:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def replace(self, rows: list[Row]) -> None:
        """Thay số liệu mà không làm lại cả bảng: dòng cũ sửa tại chỗ, dòng mất thì bỏ, dòng mới thêm cuối."""
        seen: Counter = Counter()
        fresh: dict[tuple, Row] = {}
        for row in rows:
            key = tuple(row.get(field) for field in self._fields)
            seen[key] += 1
            fresh[(*key, seen[key])] = row      # nhiều dòng cùng khóa thì thêm số thứ tự
        for index in reversed(range(len(self.rows))):
            if self._keys[index] not in fresh:
                self.beginRemoveRows(QModelIndex(), index, index)
                del self.rows[index], self._keys[index]
                self.endRemoveRows()
        self.rows = [fresh.pop(key) for key in self._keys]
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.columns) - 1))
        if fresh:
            first = len(self.rows)
            self.beginInsertRows(QModelIndex(), first, first + len(fresh) - 1)
            self.rows += fresh.values()
            self._keys += fresh
            self.endInsertRows()


class _Proxy(QSortFilterProxyModel):
    words: tuple[str, ...] = ()
    accept: Callable[[Row], bool] | None = None

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        model: _Model = self.sourceModel()
        key = model.columns[left.column()].key
        first, second = model.rows[left.row()].get(key), model.rows[right.row()].get(key)
        if first is None or second is None:
            return first is None and second is not None
        if isinstance(first, str) or isinstance(second, str):
            return str(first).lower() < str(second).lower()
        return first < second

    def filterAcceptsRow(self, number: int, parent: QModelIndex) -> bool:
        model: _Model = self.sourceModel()
        row = model.rows[number]
        if self.accept and not self.accept(row):
            return False
        if not self.words:
            return True
        text = " ".join(shown(row.get(column.key), column.kind) for column in model.columns).lower()
        return all(word in text for word in self.words)


class _BarDelegate(QStyledItemDelegate):
    """Phần trăm: số và một thanh ngang. Đầy quá mức thì thanh đổi màu và thêm dấu cảnh báo."""

    def __init__(self, alarm: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self._alarm = alarm

    def paint(self, painter: QPainter | None, option, index) -> None:
        style = option.widget.style()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor(theme.color("selected")))
        text = index.data() or ""
        if not text:
            return
        model: _Model = index.model().sourceModel()
        source = index.model().mapToSource(index)
        row = model.rows[source.row()]
        value = row[model.columns[source.column()].key]
        tone = severity(value) if self._alarm and not row.get("calm") else "accent"
        area = QRectF(option.rect).adjusted(8, 0, -8, 0)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        words = painter.fontMetrics().horizontalAdvance("100,0%") + 6
        track = QRectF(area.left(), area.center().y() - 3, max(20, area.width() - words - 18), 6)
        color = QColor(theme.color(tone))
        painter.setPen(Qt.PenStyle.NoPen)
        soft = QColor(color)
        soft.setAlphaF(.2)
        painter.setBrush(soft)
        painter.drawRoundedRect(track, 3, 3)
        filled = QRectF(track)
        filled.setWidth(track.width() * min(100, max(0, value)) / 100)
        painter.setBrush(color)
        painter.drawRoundedRect(filled, 3, 3)
        painter.setPen(QColor(theme.color("text")))
        painter.drawText(QRectF(track.right(), area.top(), words, area.height()),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        if tone in ("warning", "error"):
            side = style.pixelMetric(QStyle.PixelMetric.PM_SmallIconSize) - 2
            icons.icon("warning", tone).paint(painter, int(area.right()) - side, int(area.center().y()) - side // 2, side, side)
        painter.restore()


class DataTable(QTableView):
    chosen = pyqtSignal(object)         # Row | None: dòng đang chọn đổi, hoặc số liệu của nó vừa mới
    opened = pyqtSignal(object)         # Row: bấm đúp
    counted = pyqtSignal()              # số dòng đang hiện đổi

    def __init__(self, columns: list[Column], key: tuple[str, ...], *, sort: tuple[str, bool] | None = None,
                 mark: Callable[[Row], tuple | None] | None = None, name: str = "so_lieu") -> None:
        """``sort`` là (cột, giảm dần). ``mark(row)`` trả về (biểu tượng, màu, chữ mờ) cho đầu dòng."""
        super().__init__()
        self.setObjectName("data")
        self._name = name
        self._unfitted = set(range(len(columns)))       # cột chưa từng có giá trị nên chưa biết cần rộng bao nhiêu
        self._by_hand: set[int] = set()                 # cột người dùng đã kéo thì để yên
        self._fitting = False
        self.model_ = _Model(columns, key, mark)
        self.proxy = _Proxy(self)
        self.proxy.setSourceModel(self.model_)
        self.setModel(self.proxy)
        self.setSortingEnabled(True)
        self.sort_by(*(sort or (columns[0].key, False)))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setWordWrap(False)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(26)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsMovable(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.sectionResized.connect(lambda index, *_: self._fitting or self._by_hand.add(index))
        for index, column in enumerate(columns):
            if column.kind in _BARS:
                self.setItemDelegateForColumn(index, _BarDelegate(column.kind == "percent", self))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.more_actions: Callable[[QMenu, Row], None] | None = None
        self.selectionModel().currentRowChanged.connect(lambda *_: self.chosen.emit(self.current()))
        self.doubleClicked.connect(lambda _: self.opened.emit(self.current()))
        copy = QShortcut(QKeySequence(QKeySequence.StandardKey.Copy), self)
        copy.setContext(Qt.ShortcutContext.WidgetShortcut)
        copy.activated.connect(self.copy)

    def sort_by(self, key: str, descending: bool = True) -> None:
        order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        self.sortByColumn([column.key for column in self.model_.columns].index(key), order)

    # Số liệu

    def show_rows(self, rows: list[Row]) -> None:
        watched = self._sees_current(self.viewport().height())
        self.model_.replace(rows)
        if rows:
            self._fit_columns()
        self._keep_in_view(watched)
        self.counted.emit()
        self.chosen.emit(self.current())

    def current(self) -> Row | None:
        index = self.proxy.mapToSource(self.currentIndex())
        return self.model_.rows[index.row()] if index.isValid() else None

    def visible_rows(self, most: int | None = None) -> list[Row]:
        count = self.proxy.rowCount()
        return [self.model_.rows[self.proxy.mapToSource(self.proxy.index(i, 0)).row()] for i in range(count if most is None else min(most, count))]

    def _sees_current(self, height: int) -> bool:
        """Dòng đang chọn có nằm trong khung cao ``height`` không."""
        index = self.currentIndex()
        return index.isValid() and 0 <= self.visualRect(index).center().y() < height

    def _keep_in_view(self, watched: bool) -> None:
        """Người dùng đang nhìn dòng đó thì cuộn theo nó; đã tự cuộn đi chỗ khác thì thôi. Cột đang xem không đổi."""
        if watched and self.currentIndex().isValid() and not self._sees_current(self.viewport().height()):
            left = self.horizontalScrollBar().value()
            self.scrollTo(self.currentIndex())
            self.horizontalScrollBar().setValue(left)

    def resizeEvent(self, event) -> None:
        """Có thông báo hiện ra thì bảng thấp đi, dòng đang chọn dễ bị khuất."""
        watched = self._sees_current(event.oldSize().height())
        super().resizeEvent(event)
        self._keep_in_view(watched)

    def select(self, match: Callable[[Row], bool]) -> bool:
        """Chọn dòng đầu tiên thỏa điều kiện và cuộn tới đó."""
        for number, row in enumerate(self.visible_rows()):
            if match(row):
                self.setCurrentIndex(self.proxy.index(number, 0))
                self.scrollTo(self.currentIndex())
                return True
        return False

    def filter(self, text: str) -> None:
        self.proxy.words = tuple(text.lower().split())
        self.refilter()

    def refilter(self, accept: Callable[[Row], bool] | None = None) -> None:
        if accept:
            self.proxy.accept = accept
        self.proxy.invalidate()
        if self.model_.rows:
            self._fit_columns()
        self.counted.emit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._unfitted:      # chưa có dòng nào thì ít nhất cũng phải đọc được tiêu đề cột
            self._fit_columns()

    def refit(self) -> None:
        """Đo lại mọi cột theo các dòng đang có."""
        self._unfitted = set(range(len(self.model_.columns)))
        self._fit_columns()

    def _fit_columns(self) -> None:
        """Cột chưa đo thì đặt cho vừa. Cột đo rồi chỉ rộng thêm khi có giá trị dài hơn, để con số không bị cắt cụt."""
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        head, body = QFontMetrics(bold), self.fontMetrics()
        rows = self.visible_rows(_MEASURED)
        self._fitting = True
        for index, column in enumerate(self.model_.columns):
            if index in self._by_hand:
                continue
            most = 640 if column.kind == "path" else 320        # tên file nằm ở cuối đường dẫn, cắt mất thì không biết là file nào
            texts = {text[: most // 4] for row in rows if (text := one_line(row.get(column.key), column.kind))}
            width = max([head.horizontalAdvance(column.title) + 34, *(body.horizontalAdvance(text) + 18 for text in texts)])
            if index == 0:
                width += 24     # chỗ cho biểu tượng
            width = max(190, width) if column.kind in _BARS else min(width, most)
            if index in self._unfitted or width > self.columnWidth(index):
                self.setColumnWidth(index, width)
            if texts:
                self._unfitted.discard(index)
        self._fitting = False

    # Sao chép, xuất

    def _cells(self, rows: list[Row]) -> tuple[list[str], list[list[Any]]]:
        """Tên cột và giá trị để đưa ra ngoài; dung lượng đổi sang MB."""
        columns = self.model_.columns
        in_mb = {"size": " (MB)", "speed": " (MB/s)"}
        names = [column.title + in_mb.get(column.kind, "") for column in columns]

        def plain(row: Row, column: Column) -> Any:
            value = row.get(column.key)
            if column.kind in in_mb and value is not None:
                return round(value / units.MB, 3)
            return round(value, 4) if isinstance(value, float) else value

        return names, [[plain(row, column) for column in columns] for row in rows]

    def _selected(self) -> list[Row]:
        numbers = sorted(index.row() for index in self.selectionModel().selectedRows())
        return [self.model_.rows[self.proxy.mapToSource(self.proxy.index(number, 0)).row()] for number in numbers]

    def copy(self) -> None:
        if rows := self._selected():
            names, cells = self._cells(rows)
            QApplication.clipboard().setText(export.to_tsv(cells, names))

    def _context_menu(self, point) -> None:
        index = self.indexAt(point)
        row = self.current() if index.isValid() else None
        menu = QMenu(self)
        if row is not None:
            if self.more_actions:
                self.more_actions(menu, row)
                menu.addSeparator()
            column = self.model_.columns[self.proxy.mapToSource(index).column()]
            text = export.format_value(row.get(column.key))
            menu.addAction("Sao chép ô này", lambda: QApplication.clipboard().setText(text))
            menu.addAction("Sao chép dòng đang chọn\tCtrl+C", self.copy)
            menu.addAction("Xem đầy đủ dòng này", lambda: self.show_details(row))
        menu.addAction("Xuất ra file…", self.export)
        menu.exec(self.viewport().mapToGlobal(point))
        menu.deleteLater()

    def show_details(self, row: Row) -> None:
        width = max(len(column.title) for column in self.model_.columns)
        lines = [f"{column.title:<{width}}  {shown(row.get(column.key), column.kind)}" for column in self.model_.columns]
        TextDialog("Chi tiết", "\n".join(lines), self.window()).show()

    def export(self) -> None:
        path, chosen = QFileDialog.getSaveFileName(
            self, "Xuất số liệu", str(Path.home() / f"{self._name}.xlsx"), "Excel (*.xlsx);;CSV (*.csv)")
        if not path:
            return
        if not Path(path).suffix:
            path += ".csv" if "csv" in chosen else ".xlsx"
        try:
            self.export_to(path)
        except Exception as error:
            show_error(self, "Không xuất được", error)

    def export_to(self, path: str) -> None:
        names, cells = self._cells(self.visible_rows())
        export.write_file(path, names, cells)
