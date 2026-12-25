"""Object Browser: cây đối tượng của một schema, tải khi mở nhánh."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6 import sip
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFrame, QHBoxLayout, QLineEdit, QMenu, QToolButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core.source import typed_link, typed_name
from ..core.units import number
from ..db import dictionary
from ..db.dictionary import DbObject
from . import icons
from .widgets import label
from .workspace import Workspace

_LABELS = {
    "TABLE": "Tables", "VIEW": "Views", "MATERIALIZED VIEW": "Materialized views",
    "PACKAGE": "Packages", "PROCEDURE": "Procedures", "FUNCTION": "Functions",
    "TRIGGER": "Triggers", "TYPE": "Types", "SEQUENCE": "Sequences", "SYNONYM": "Synonyms",
    "INDEX": "Indexes", "DATABASE LINK": "Database links", "QUEUE": "Queues", "JOB": "Jobs",
    "JAVA SOURCE": "Java sources", "JAVA CLASS": "Java classes", "JAVA RESOURCE": "Java resources",
}
_DATA_TYPES = ("TABLE", "VIEW", "MATERIALIZED VIEW", "SYNONYM")
_WITH_CHILDREN = {"TABLE", "VIEW", "MATERIALIZED VIEW", "PACKAGE", "TYPE", "SYNONYM", *dictionary.DETAILS}
_ROLE = Qt.ItemDataRole.UserRole


@dataclass(frozen=True)
class Branch:
    """Một nhánh chưa tải: kind là tên hàm tải, target là đối tượng cha."""

    kind: str
    target: DbObject | None = None


@dataclass(frozen=True)
class Member:
    """Thủ tục hoặc hàm bên trong một package."""

    package: DbObject
    name: str


def _notice(text: str) -> QTreeWidgetItem:
    item = QTreeWidgetItem([text])
    item.setDisabled(True)
    return item


def _in_tree(item: QTreeWidgetItem) -> bool:
    """Cây tải lại thì mọi dòng cũ bị Qt xóa hẳn; động vào dòng đã xóa là lỗi."""
    return not sip.isdeleted(item) and item.treeWidget() is not None


class ObjectBrowser(QWidget):
    query_wanted = pyqtSignal(object)       # DbObject: xem dữ liệu
    edit_wanted = pyqtSignal(object)        # DbObject: mở mã nguồn
    ddl_wanted = pyqtSignal(object)         # DbObject: xem câu CREATE
    test_wanted = pyqtSignal(object, object)  # DbObject, tên thủ tục hoặc None
    insert_wanted = pyqtSignal(str)
    failed = pyqtSignal(str)
    close_wanted = pyqtSignal()

    def __init__(self, workspace: Workspace) -> None:
        super().__init__()
        self.workspace = workspace
        self._round = 0     # tăng mỗi lần cây tải lại
        self._build_title_bar()
        self.schema = QComboBox(editable=True)
        self.schema.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.schema.setToolTip("Schema")
        self.filter = QLineEdit(placeholderText="Lọc theo tên, dùng được %", clearButtonEnabled=True)
        self.filter.addAction(icons.icon("search", "muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(18)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.itemActivated.connect(self._activate)
        card = QFrame()
        card.setObjectName("browserBody")
        box = QVBoxLayout(card)
        box.setContentsMargins(10, 4, 4, 6)
        box.setSpacing(8)
        for field in (self.schema, self.filter):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 6, 0)
            row.addWidget(field)
            box.addLayout(row)
        box.addWidget(self.tree, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 0, 8)
        layout.addWidget(card)

        self._delay = QTimer(self, singleShot=True, interval=450)
        self._delay.timeout.connect(self.reload)
        self.filter.textChanged.connect(lambda _: self._delay.start())
        self.filter.returnPressed.connect(self.reload)
        self.schema.activated.connect(lambda _: self.reload())
        self.schema.lineEdit().returnPressed.connect(self.reload)
        workspace.connected.connect(self._connected)
        workspace.disconnected.connect(self._cleared)
        self._cleared()

    def _build_title_bar(self) -> None:
        """Đầu thẻ, dùng làm thanh tiêu đề của khung neo nên vẫn kéo được sang bên kia."""
        frame = QFrame()
        frame.setObjectName("browserTitle")
        row = QHBoxLayout(frame)
        row.setContentsMargins(12, 6, 6, 4)
        row.setSpacing(0)
        row.addWidget(label("Object Browser", kind="title"), 1)
        for name, tip, action in (("refresh", "Tải lại", self.reload), ("close", "Ẩn (Ctrl+B)", self.close_wanted.emit)):
            button = QToolButton(toolTip=tip)
            button.setIcon(icons.icon(name, "muted"))
            button.clicked.connect(lambda _=False, action=action: action())
            row.addWidget(button)
        self.title_bar = QWidget()
        box = QHBoxLayout(self.title_bar)
        box.setContentsMargins(8, 0, 0, 0)
        box.addWidget(frame)

    def _cleared(self) -> None:
        self.tree.clear()
        self.schema.clear()
        self.setEnabled(False)

    def _connected(self) -> None:
        self.setEnabled(True)
        self.schema.clear()
        self.schema.addItem(self.workspace.user)
        self.reload()

        def fill(names: list[str]) -> None:
            current = self.schema.currentText()
            self.schema.clear()
            self.schema.addItems(names)
            self.schema.setCurrentText(current)

        self.workspace.util.submit(dictionary.schemas, fill, self._error, self)

    @property
    def owner(self) -> str:
        return self.schema.currentText().strip().upper()

    def reload(self) -> None:
        self._delay.stop()
        if not self.workspace.is_connected:
            return
        self._round += 1
        opened = {
            self.tree.topLevelItem(i).data(0, _ROLE).kind
            for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()
        }
        self.tree.clear()
        for object_type in dictionary.OBJECT_TYPES:
            item = QTreeWidgetItem([_LABELS[object_type]])
            item.setIcon(0, icons.object_icon(object_type))
            self._make_branch(item, Branch(object_type))
            self.tree.addTopLevelItem(item)
            if object_type in opened:
                item.setExpanded(True)

    def _make_branch(self, item: QTreeWidgetItem, branch: Branch) -> None:
        item.setData(0, _ROLE, branch)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)

    def _error(self, error: Exception) -> None:
        self.failed.emit(str(error))

    # Tải nhánh

    def _expand(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, _ROLE)
        if item.childCount():
            return
        if isinstance(data, DbObject):
            self._add_details(item, data)
        elif isinstance(data, Branch):
            self._load(item, data)

    def _load(self, item: QTreeWidgetItem, branch: Branch) -> None:
        """Tải một nhánh. Danh sách dài về từng trang, mỗi trang là một việc riêng của phiên phụ nên việc khác xen được vào giữa."""
        waiting = _notice("đang tải…")
        item.addChild(waiting)
        session, current, target = self.workspace.util, self._round, branch.target
        owner, pattern = self.owner, self.filter.text()

        def pages(connection):
            if target is None:
                yield from dictionary.list_objects(connection, owner, branch.kind, pattern)
            else:
                yield getattr(dictionary, branch.kind)(connection, target.owner, target.name)

        def first(connection):
            if current == self._round:      # cây đã tải lại trong lúc xếp hàng thì khỏi hỏi Oracle
                return following(pages(connection))

        def following(source):
            return source, next(source, [])

        def show(answer) -> None:
            if answer is None:
                return
            source, rows = answer
            more = len(rows) >= dictionary.PAGE
            if not _in_tree(waiting):
                if more:
                    session.submit(lambda _: source.close())
                return
            item.insertChildren(item.childCount() - 1, self._children(branch, rows))
            if target is None:
                item.setText(0, f"{_LABELS[branch.kind]} ({number(item.childCount() - 1)}{'…' if more else ''})")
            if more:
                session.submit(lambda _: following(source), show, failed, self)
            elif item.childCount() > 1:
                item.removeChild(waiting)
            else:
                waiting.setText(0, "(trống)")

        def failed(error: Exception) -> None:
            if _in_tree(waiting):
                item.takeChildren()
                item.setExpanded(False)
                if target is None:
                    item.setText(0, _LABELS[branch.kind])
            self._error(error)

        session.submit(first, show, failed, self)

    def _children(self, branch: Branch, rows) -> list[QTreeWidgetItem]:
        children = []
        for row in rows:
            if isinstance(row, DbObject):
                child = QTreeWidgetItem([row.name])
                child.setIcon(0, icons.object_icon(row.type, row.valid))
                child.setData(0, _ROLE, row)
                if not row.valid:
                    child.setToolTip(0, "Đang INVALID (spec hoặc body)" if row.type in ("PACKAGE", "TYPE") else "Đang INVALID")
                if row.type in _WITH_CHILDREN:
                    child.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            elif isinstance(row, dictionary.Column):
                child = QTreeWidgetItem([f"{row.name}   {row.type}{'' if row.nullable else ' NOT NULL'}"])
                child.setIcon(0, icons.object_icon("COLUMN"))
                child.setData(0, _ROLE, row)
                child.setToolTip(0, row.comment)
            elif isinstance(row, str):
                child = QTreeWidgetItem([row])
                child.setIcon(0, icons.object_icon("PROCEDURE"))
                child.setData(0, _ROLE, Member(branch.target, row))
            else:
                child = QTreeWidgetItem([f"{row[0]}   {row[1]}"])
                child.setIcon(0, icons.icon("info", "muted") if branch.kind in dictionary.DETAILS.values() else icons.object_icon("INDEX"))
                child.setToolTip(0, row[1])
            children.append(child)
        return children

    def _add_details(self, item: QTreeWidgetItem, target: DbObject) -> None:
        if target.type == "PACKAGE" or target.type == "TYPE":
            self._load(item, Branch("package_members", target))
        elif target.type == "SYNONYM":
            self._load_synonym(item, target)
        elif target.type in dictionary.DETAILS:
            self._load(item, Branch(dictionary.DETAILS[target.type], target))
        else:
            groups = [("Columns", "columns")]
            if target.type != "VIEW":
                groups += [("Constraints", "constraints"), ("Indexes", "indexes")]
            groups.append(("Triggers", "triggers"))
            for text, kind in groups:
                child = QTreeWidgetItem([text])
                child.setIcon(0, icons.icon("folder", "muted"))
                self._make_branch(child, Branch(kind, target))
                item.addChild(child)
            item.child(0).setExpanded(True)

    def _load_synonym(self, item: QTreeWidgetItem, synonym: DbObject) -> None:
        def done(found: DbObject | None) -> None:
            if _in_tree(item) and not item.childCount():
                if found and found != synonym:
                    item.addChildren(self._children(Branch("synonym", synonym), [found]))
                    item.child(0).setText(0, f"{found.owner}.{found.name}")
                else:
                    item.addChild(_notice("(trống)"))

        self.workspace.util.submit(
            lambda c: dictionary.resolve(c, synonym.owner, synonym.name), done, self._error, self
        )

    # Thao tác

    def _activate(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, _ROLE)
        if isinstance(data, DbObject):
            if data.type in dictionary.SOURCE_TYPES:
                self.edit_wanted.emit(data)
            elif data.type in _DATA_TYPES:
                self.query_wanted.emit(data)
            elif data.type in dictionary.WITHOUT_DDL:
                self.failed.emit("Database chỉ giữ bản đã biên dịch của Java class và resource, không có câu lệnh để xem.")
            else:
                self.ddl_wanted.emit(data)
        elif isinstance(data, dictionary.Column):
            self.insert_wanted.emit(typed_name(data.name))

    def _context_menu(self, point) -> None:
        item = self.tree.itemAt(point)
        data = item.data(0, _ROLE) if item else None
        menu = QMenu(self)
        if isinstance(data, DbObject):
            if data.type in _DATA_TYPES:
                menu.addAction("Xem dữ liệu", lambda: self.query_wanted.emit(data))
            if data.type in dictionary.SOURCE_TYPES:
                menu.addAction("Sửa mã nguồn", lambda: self.edit_wanted.emit(data))
            if data.type in ("PROCEDURE", "FUNCTION"):
                menu.addAction("Chạy thử (Test)", lambda: self.test_wanted.emit(data, None))
            if data.type not in dictionary.WITHOUT_DDL:
                menu.addAction("Xem câu lệnh DDL", lambda: self.ddl_wanted.emit(data))
                menu.addSeparator()
            self._name_actions(menu, typed_link(data.name) if data.type == "DATABASE LINK" else typed_name(data.name))
        elif isinstance(data, Member):
            menu.addAction("Chạy thử (Test)", lambda: self.test_wanted.emit(data.package, data.name))
            menu.addAction("Mở package", lambda: self.edit_wanted.emit(data.package))
            menu.addSeparator()
            self._name_actions(menu, f"{typed_name(data.package.name)}.{typed_name(data.name)}")
        elif isinstance(data, dictionary.Column):
            self._name_actions(menu, typed_name(data.name))
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _name_actions(self, menu: QMenu, name: str) -> None:
        menu.addAction("Chèn tên vào ô soạn thảo", lambda: self.insert_wanted.emit(name))
        menu.addAction("Sao chép tên", lambda: QApplication.clipboard().setText(name))
