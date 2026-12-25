"""Các cửa sổ làm việc: SQL, Program, Test."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QDateTime, QEventLoop, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QTextCursor, QTextFormat
from PyQt6.QtWidgets import (
    QComboBox, QFileDialog, QHeaderView, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
    QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..core import errors, splitter, variables
from ..core.export import format_value
from ..core.lexer import line_col
from ..core.source import BROKEN, to_create
from ..core.splitter import DDL, DML, PLSQL, QUERY, SQLPLUS, Statement
from ..core.testblock import TestBind
from ..db import dictionary, executor
from ..db.backend import DbError
from ..db.dictionary import DbObject
from ..db.executor import Bind, Result, RowSet
from ..db.session import Errand, Session
from . import icons, theme
from .completion import Completer
from .dialogs import BindsDialog, ValuesDialog, ask, choose, show_error
from .editor import EditorPane, SqlEditor
from .grid import ResultGrid
from .widgets import Card
from .workspace import ConnectionChanged, Workspace

_MAX_RESULT_TABS = 10
READ_ONLY_MESSAGE = "Kết nối này đang ở chế độ chỉ đọc."


def settle(parent: QWidget, title: str, sessions: list[Session]) -> bool:
    """Hỏi rồi commit hoặc rollback, chờ có kết quả. False nếu hủy hoặc commit lỗi."""
    pending = [session for session in sessions if session.alive and session.pending]
    if not pending:
        return True
    answer = choose(parent, title, "Có thay đổi chưa commit.", ["Rollback", "Commit"])
    if answer < 0:
        return False
    failures: list[Exception] = []
    waiting = QEventLoop()
    left = len(pending)

    def finished(error: Exception | None = None) -> None:
        nonlocal left
        left -= 1
        if error:
            failures.append(error)
        if not left:
            waiting.quit()

    for session in pending:
        action = session.commit if answer == 1 else session.rollback
        action(lambda _: finished(), finished)
    waiting.exec()      # phải biết chắc kết quả rồi mới đóng phiên
    if failures and answer == 1:
        show_error(parent, "Không commit được", failures[0])
        return False
    return True


class SourceChanged(Exception):
    """Mã nguồn trên database đã khác với bản đang sửa."""


class PendingChanges(Exception):
    """Sắp chạy DDL mà phiên lại đang có thay đổi chưa commit người dùng chưa được hỏi tới."""


def read_text(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):      # Notepad gọi là "Unicode"
        return raw.decode("utf-16", errors="replace")
    text = raw.decode("utf-8-sig", errors="replace")
    broken = text.count(BROKEN)
    if broken and broken * 2 > len(re.findall(r"[^\x00-\x7f]", text)):     # hỏng nhiều hơn đúng: không phải UTF-8 mà là bảng mã cũ
        return raw.decode("cp1258", errors="replace")
    return text


def explained(error: Exception | str) -> str:
    """Nguyên văn lỗi, thêm gợi ý nếu có."""
    message = str(error)
    hint = errors.hint_for(message)
    return f"{message}\n{hint}" if hint else message


def stack(*parts: tuple[QWidget, int]) -> QSplitter:
    """Các thẻ xếp dọc, kéo được khoảng giữa; số đi kèm là chiều cao ban đầu."""
    split = QSplitter(Qt.Orientation.Vertical)
    for widget, _ in parts:
        split.addWidget(Card(widget))
    split.setSizes([size for _, size in parts])
    split.setChildrenCollapsible(False)
    return split


class MessageLog(QPlainTextEdit):
    _TONE = QTextFormat.Property.UserProperty + 1

    def __init__(self) -> None:
        super().__init__(readOnly=True)
        self.setMaximumBlockCount(20_000)
        self.setObjectName("log")
        theme.notifier.changed.connect(self._recolor)

    def write(self, text: str, tone: str = "text", stamp: bool = True) -> None:
        cursor = self.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        style = cursor.charFormat()
        style.setForeground(QColor(theme.color(tone)))
        style.setProperty(self._TONE, tone)
        prefix = QDateTime.currentDateTime().toString("HH:mm:ss  ") if stamp else ""
        cursor.insertText(("\n" if self.document().characterCount() > 1 else "") + prefix + text, style)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def _recolor(self) -> None:
        """Đổi màu các dòng đã ghi khi đổi sáng/tối."""
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        block = self.document().begin()
        while block.isValid():
            cursor.setPosition(block.position())
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            style = cursor.charFormat()
            if tone := style.property(self._TONE):
                style.setForeground(QColor(theme.color(tone)))
                cursor.setCharFormat(style)
            block = block.next()
        cursor.endEditBlock()


class WorkWindow(QWidget):
    """Phần chung của mọi cửa sổ."""

    title_changed = pyqtSignal()
    state_changed = pyqtSignal()
    icon_name = "sql"
    can_run = can_save = True       # nút Chạy, nút Lưu có tác dụng ở cửa sổ này
    can_explain = False
    file_filter = "SQL (*.sql *.pls *.pck *.pks *.pkb *.prc *.fnc *.trg *.txt);;Mọi file (*)"

    def __init__(self, workspace: Workspace, completer: Completer, title: str) -> None:
        super().__init__()
        self.workspace = workspace
        self.completer = completer
        self.title = title
        self.path: Path | None = None
        self._newline = os.linesep      # file đang có thì giữ kiểu xuống dòng của nó
        self.running = False
        self.panes: list[EditorPane] = []

    # Trình soạn thảo

    def new_pane(self) -> EditorPane:
        pane = EditorPane(self.workspace.settings.font_size, self)
        self.completer.attach(pane.editor)
        pane.editor.modificationChanged.connect(lambda _: self.title_changed.emit())
        pane.editor.cursorPositionChanged.connect(lambda *_: self.state_changed.emit())
        self.panes.append(pane)
        return pane

    @property
    def pane(self) -> EditorPane:
        return self.panes[0]

    @property
    def editor(self) -> SqlEditor:
        return self.pane.editor

    @property
    def modified(self) -> bool:
        return any(pane.editor.isModified() for pane in self.panes)

    @property
    def tab_title(self) -> str:
        return self.title

    # Phiên

    @property
    def session(self) -> Session | None:
        """Phiên mà cửa sổ này chạy lệnh."""
        return self.workspace.main

    @property
    def transaction_session(self) -> Session | None:
        """Phiên mà nút Commit, Rollback tác động khi cửa sổ này đang mở."""
        return self.workspace.main

    @property
    def busy(self) -> bool:
        """Có gì đó đang chạy mà nút Dừng dừng được."""
        return self.running or bool(self.session and self.session.busy)

    def ready(self, session: Session | None) -> bool:
        if session is None or not session.alive:
            show_error(self, "Chưa kết nối", "Hãy kết nối tới Oracle trước (Ctrl+L).")
            return False
        return not self.running

    def set_running(self, on: bool) -> None:
        self.running = on
        self.state_changed.emit()

    def stop(self) -> None:
        for grid in self.findChildren(ResultGrid):
            grid.stop()
        if self.session:
            self.session.cancel()

    def execute(self) -> None: ...

    def explain(self) -> None: ...

    # File

    def open_file(self, path: str) -> None:
        text = read_text(path)
        self._newline = "\r\n" if "\r\n" in text else "\n"
        self.editor.set_source(text)
        self._set_path(path)

    def _set_path(self, path: str) -> None:
        self.path = Path(path)
        self.title = self.path.name
        self.title_changed.emit()

    def file_text(self) -> str:
        return self.editor.text()

    def save(self) -> bool:
        return self._write(str(self.path)) if self.path else self.save_as()

    def save_as(self) -> bool:
        name = re.sub(r'[\s\\/:*?"<>|]+', "_", self.title.lower())       # tên Java có dấu gạch chéo, và Windows cấm vài ký tự
        start = str(self.path or Path.home() / f"{name}.sql")
        path, _ = QFileDialog.getSaveFileName(self, "Lưu file", start, self.file_filter)
        if not path:
            return False
        return self._write(path if Path(path).suffix else path + ".sql")

    def _write(self, path: str) -> bool:
        try:
            Path(path).write_text(self.file_text(), encoding="utf-8", newline=self._newline)
        except OSError as error:
            show_error(self, "Không lưu được file", error)
            return False
        for pane in self.panes:
            pane.editor.setModified(False)
        self._set_path(path)
        return True

    def confirm_close(self) -> bool:
        if self.modified:
            answer = choose(self, "Đóng cửa sổ", f"“{self.title}” có thay đổi chưa lưu.", ["Lưu", "Bỏ thay đổi"])
            if answer < 0 or (answer == 0 and not self.save()):
                return False
        return True

    def release(self) -> None:
        """Giải phóng tài nguyên trên máy chủ trước khi đóng."""


class SqlWindow(WorkWindow):
    icon_name = "sql"
    can_explain = True

    def __init__(self, workspace, completer, title: str, text: str = "") -> None:
        super().__init__(workspace, completer, title)
        self._own: Session | None = None
        self._opening: object | None = None     # lần mở phiên riêng gần nhất
        self._errand: Errand | None = None      # đang lấy câu lệnh DDL
        self._result_number = 0
        self._values: dict[str, str] = {}
        self._binds: dict[str, Bind] = {}
        self._source = ""               # văn bản trước khi thay biến
        self._base = 0                  # vị trí của đoạn đang chạy trong ô soạn thảo
        self._substituted: variables.Substituted | None = None
        pane = self.new_pane()
        self.output = MessageLog()
        self.output.setFont(theme.monospace(workspace.settings.font_size))
        self.log = MessageLog()
        self.results = QTabWidget()
        self.results.setDocumentMode(True)
        self.results.addTab(self.output, "Output")
        self.results.addTab(self.log, "Thông báo")
        self.results.setCurrentWidget(self.log)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 8, 8)
        layout.addWidget(stack((pane, 420), (self.results, 320)))
        if text:
            self.editor.setText(text)

    @property
    def session(self) -> Session | None:
        return self._own if self._own and self._own.alive else self.workspace.main

    @property
    def transaction_session(self) -> Session | None:
        return self.session

    @property
    def owns_session(self) -> bool:
        return self._own is not None

    def drop_own_session(self) -> None:
        """Bỏ phiên riêng khi kết nối đổi, để tab không chạy nhầm trên database cũ."""
        if self._own:
            own, self._own = self._own, None
            own.close()

    def use_own_session(self, then: Callable[[], None] | None = None) -> None:
        """Mở phiên riêng rồi làm ``then``; không mở được thì dùng phiên chung."""
        self._opening = attempt = object()
        self.set_running(True)

        def finished() -> None:
            self.set_running(False)
            if then:
                then()

        def done(session: Session) -> None:
            if attempt is not self._opening:
                session.close()
                return
            self._own = session
            session.transaction_changed.connect(lambda _: self.workspace.transaction_changed.emit())
            self.log.write("Cửa sổ này dùng phiên riêng.", "muted")
            finished()

        def failed(error: Exception) -> None:
            if attempt is not self._opening:    # kết nối đã đổi, lần mở sau lo tiếp
                return
            if isinstance(error, ConnectionChanged):
                self.set_running(False)
                return
            self.log.write(f"Không mở được phiên riêng, dùng phiên chung: {error}", "warning")
            finished()

        self.workspace.open_session(done, failed, self)

    def load_ddl(self, target: DbObject, then: Callable[[], None]) -> None:
        """Điền câu CREATE của một đối tượng. Database lớn có thể mất nửa phút, nên chạy riêng và dừng được."""
        self.log.write(f"Đang lấy câu lệnh DDL của {target.owner}.{target.name}… Có thể mất một lúc, bấm Dừng nếu không muốn chờ.", "muted")
        self.editor.setReadOnly(True)       # chữ gõ vào lúc này sẽ bị ghi đè
        self.set_running(True)
        started = time.monotonic()

        def finish(text: str, tone: str) -> None:
            self._errand = None
            self.editor.setReadOnly(False)
            self.log.write(text, tone)
            self.set_running(False)

        def done(ddl: str) -> None:
            self.editor.set_source(ddl + "\n")
            finish(f"Đã lấy câu lệnh DDL, {time.monotonic() - started:.1f} giây", "success")
            if BROKEN in ddl:
                self.log.write(f"Câu lệnh có ký tự hỏng, đang hiện là {BROKEN}. Chạy lại câu này là ghi {BROKEN} vào database.", "warning")
            then()

        self._errand = self.workspace.spare.run(
            lambda connection: dictionary.ddl(connection, target.owner, target.name, target.type), done,
            lambda error: finish(f"Không lấy được câu lệnh DDL. {explained(error)}", "error"), self,
        )

    def stop(self) -> None:
        if self._errand:
            self._errand.stop()
        else:
            super().stop()

    # Chạy lệnh

    def _chosen(self) -> tuple[str, int, list[Statement]] | None:
        """(đoạn văn bản, vị trí, câu lệnh) từ phần đang chọn hoặc tại con trỏ."""
        text = self.editor.text()
        if selection := self.editor.selection_offsets():
            chunk = text[slice(*selection)]
            statements = splitter.split(chunk)
            return (chunk, selection[0], statements) if statements else None
        statement = splitter.statement_at(text, self.editor.cursor_offset())
        if statement is None:
            return None
        chunk = text[statement.start : statement.span_end]
        return chunk, statement.start, splitter.split(chunk)

    def _prepare(self) -> list[Statement] | None:
        chosen = self._chosen()
        if chosen is None:
            self.log.write("Không có câu lệnh nào ở vị trí con trỏ.", "muted")
            return None
        chunk, self._base, statements = chosen
        skipped = [range(s.start, s.end) for s in statements if s.kind == SQLPLUS]      # như "connect &1/&2"
        names = [] if splitter.define_off(splitter.split(self.editor.text())) else variables.unique_names(
            item for item in variables.find_substitutions(chunk) if not any(item.start in line for line in skipped)
        )
        values = {}
        if names:
            dialog = ValuesDialog(names, self._values, self)
            if not ask(dialog):
                return None
            values = dialog.values()
            self._values.update(values)
        self._source = chunk
        self._substituted = variables.Substituted(chunk, values)
        return splitter.split(self._substituted.text) if values else statements

    def execute(self) -> None:
        if not self.ready(self.session):
            return
        statements = self._prepare()
        if not statements:
            return
        if self.workspace.read_only and not all(splitter.is_harmless(s) for s in statements):
            self.log.write(READ_ONLY_MESSAGE, "error")
            self.results.setCurrentWidget(self.log)
            return
        has_ddl = any(s.kind == DDL for s in statements)
        if asked := self.session.pending and has_ddl:
            if choose(
                self, "DDL sẽ tự commit", "Phiên này đang có thay đổi chưa commit.",
                ["Vẫn chạy"], "Oracle tự commit các thay đổi đó khi chạy câu DDL.",
            ) != 0:
                return
        binds = self._ask_binds(statements)
        if binds is None:
            return
        self.editor.clear_errors()
        self._clear_results()
        self._broken = False
        self.set_running(True)
        self._run_next(statements, binds, 0, guard=has_ddl and not asked)

    def _ask_binds(self, statements: list[Statement]) -> dict[str, Bind] | None:
        names = dict.fromkeys(
            name for s in statements if s.kind in (QUERY, DML, PLSQL) for name in variables.find_binds(s.text)
        )
        if not names:
            return {}
        dialog = BindsDialog(list(names), self._binds, self)
        if not ask(dialog):
            return None
        self._binds.update({bind.name: bind for bind in dialog.binds()})
        return self._binds

    def _run_next(self, statements: list[Statement], binds: dict[str, Bind], index: int, guard: bool = False) -> None:
        """Chạy câu thứ ``index`` rồi tới các câu sau.

        ``guard``: câu đầu tiên phải kiểm tra lại giao dịch ngay trên phiên, vì cửa sổ khác dùng chung
        phiên có thể vừa chạy xong một câu DML mà lúc bấm chạy chưa biết.
        """
        while index < len(statements) and statements[index].kind == SQLPLUS:
            self.log.write(f"Bỏ qua lệnh SQL*Plus: {statements[index].text}", "muted")
            index += 1
        if index >= len(statements):
            self.set_running(False)
            if self._broken:    # câu sau có kết quả thì cũng đừng che mất lỗi biên dịch của câu trước
                self.results.setCurrentWidget(self.log)
            return
        statement = statements[index]
        used = [binds[n] for n in variables.find_binds(statement.text)] if statement.kind in (QUERY, DML, PLSQL) else []
        page = self.workspace.settings.page_size

        def job(connection):
            if guard and connection.in_transaction():
                raise PendingChanges
            result = executor.execute(connection, statement.text, statement.kind, page=page, binds=used)
            if result.compiled_with_errors and (header := splitter.parse_unit(statement.text)):
                rows = dictionary.compile_errors(
                    connection, header.owner or connection.username, header.name, header.type
                )
                return result, rows
            return result, []

        def done(outcome) -> None:
            self._show(statement, *outcome)
            self._run_next(statements, binds, index + 1)

        def failed(error: Exception) -> None:
            if isinstance(error, PendingChanges):
                self.set_running(False)
                self.log.write("Chưa chạy: cửa sổ khác vừa để lại thay đổi chưa commit trên phiên chung, mà câu DDL sẽ "
                               "commit luôn. Hãy Commit hoặc Rollback rồi chạy lại.", "warning")
                self.results.setCurrentWidget(self.log)
                return
            self._show_failure(statement, error)
            left = len(statements) - index - 1
            if left:
                self.log.write(f"Dừng lại, còn {left} câu chưa chạy.", "warning")
            self.set_running(False)

        self.session.submit(job, done, failed, self)

    def _show(self, statement: Statement, result: Result, compile_rows: list) -> None:
        seconds = f"{result.elapsed:.3f} giây"
        for line in result.output:
            self.output.write(line, stamp=False)
        if result.rowset:
            self._add_grid(result.rowset, result.elapsed, statement.text)
            self.log.write(f"Truy vấn xong, {seconds}", "success")
        elif result.compiled_with_errors:
            self._show_compile_errors(statement, compile_rows)
        else:
            text = {
                DML: f"{result.rowcount} dòng bị tác động, {seconds}. Chưa commit.",
                DDL: f"Đã chạy DDL, {seconds}", PLSQL: f"Khối PL/SQL chạy xong, {seconds}",
            }.get(result.kind, f"Xong, {seconds}")
            self.log.write(text, "success")
            if result.output:
                self.results.setCurrentWidget(self.output)
            elif self.results.count() == 2:
                self.results.setCurrentWidget(self.log)

    def _add_grid(self, rowset: RowSet, elapsed: float, sql: str) -> None:
        grid = ResultGrid(rowset, self.session, page=self.workspace.settings.page_size, elapsed=elapsed, sql=sql)
        grid.message.connect(lambda text: self.log.write(text))
        grid.state_changed.connect(self.state_changed)
        if self.results.count() - 2 >= _MAX_RESULT_TABS:
            self._drop_grid(0)
        self._result_number += 1
        title = f"Kết quả {self._result_number}" if self._result_number > 1 else "Kết quả"
        self.results.insertTab(self.results.count() - 2, grid, title)
        self.results.setCurrentWidget(grid)

    def _drop_grid(self, index: int) -> None:
        widget = self.results.widget(index)
        self.results.removeTab(index)
        if isinstance(widget, ResultGrid):
            widget.release()
        widget.deleteLater()

    def _clear_results(self) -> None:
        while self.results.count() > 2:
            self._drop_grid(0)
        self._result_number = 0
        self.output.clear()

    def _position(self, offset: int) -> tuple[int, int]:
        """Vị trí trong đoạn đã thay biến -> (dòng, cột) trong ô soạn thảo."""
        original = self._substituted.original_offset(offset)
        return line_col(self.editor.text(), self._base + original)

    def _show_failure(self, statement: Statement, error: Exception) -> None:
        message = str(error)
        self.log.write(explained(error), "error")
        show_early_output(error, self.output, self.log)
        self.results.setCurrentWidget(self.log)
        start_line, start_column = self._position(statement.start)
        located = errors.block_errors(message, 0) if statement.kind == PLSQL else []
        if located:
            located = errors.on_screen(located, statement, self._position)
            for item in located:
                self.editor.show_error(item.line, item.column)
            self.editor.go_to(located[0].line, located[0].column)
        elif isinstance(error, DbError) and error.offset is not None:
            line, column = self._position(statement.start + statement.shift + errors.char_offset(statement.text, error.offset))
            self.editor.show_error(line, column)
            self.editor.go_to(line, column)
        elif error_is_real(message):
            self.editor.show_error(start_line, start_column)

    def _show_compile_errors(self, statement: Statement, rows: list) -> None:
        found = errors.on_screen(errors.map_compile_errors(statement.text, 0, 0, rows), statement, self._position)
        self._broken = True
        self.log.write(f"Biên dịch có {len(found)} lỗi:", "error")
        for item in found:
            self.log.write(f"  dòng {item.line + 1}, cột {item.column + 1}: {item.message}", "error", stamp=False)
            self.editor.show_error(item.line, item.column, item.message)
        if found:
            self.editor.go_to(found[0].line, found[0].column)

    # Kế hoạch thực thi

    def explain(self) -> None:
        if not self.ready(self.session):
            return
        statements = self._prepare()
        if not statements:
            return
        statement = statements[0]
        if statement.kind not in (QUERY, DML):
            self.log.write("Explain Plan chỉ dùng cho SELECT, INSERT, UPDATE, DELETE, MERGE.", "muted")
            self.results.setCurrentWidget(self.log)
            return
        self.editor.clear_errors()
        self.set_running(True)

        def done(plan) -> None:
            self.set_running(False)
            view = PlanView(*plan)
            for index in range(self.results.count()):
                if isinstance(self.results.widget(index), PlanView):
                    self._drop_grid(index)
                    break
            self.results.insertTab(self.results.count() - 2, view, "Explain Plan")
            self.results.setCurrentWidget(view)

        def failed(error: Exception) -> None:
            self.set_running(False)
            self._show_failure(statement, DbError(str(error)))

        self.session.submit(lambda c: executor.explain(c, statement.text), done, failed, self)

    # Đóng

    def confirm_close(self) -> bool:
        if self._own and not settle(self, f"Đóng “{self.title}”", [self._own]):
            return False
        # Cửa sổ SQL thường chỉ là nháp, chỉ hỏi lưu khi nó gắn với một file.
        return super().confirm_close() if self.path else True

    def release(self) -> None:
        for index in range(self.results.count()):
            if isinstance(grid := self.results.widget(index), ResultGrid):
                grid.release()
        if self._own:
            own, self._own = self._own, None
            own.submit(lambda _: None, lambda _: own.close())


def show_early_output(error: Exception, output: MessageLog, log: MessageLog) -> None:
    """Hiện những dòng khối PL/SQL đã in trước khi gặp lỗi."""
    if lines := getattr(error, "output", []):
        for line in lines:
            output.write(line, stamp=False)
        log.write(f"Khối đã in {len(lines)} dòng trước khi lỗi, xem ở tab Output.", "muted")


def error_is_real(message: str) -> bool:
    return errors.error_code(message) not in ("ORA-01013", *errors.CONNECTION_LOST)


class PlanView(QTabWidget):
    def __init__(self, steps: list[executor.PlanStep], text: str) -> None:
        super().__init__()
        self.setTabPosition(QTabWidget.TabPosition.South)
        self.setDocumentMode(True)
        tree = QTreeWidget()
        tree.setHeaderLabels(["Bước", "Đối tượng", "Cost", "Số dòng", "Bytes", "Điều kiện"])
        items: dict[int, QTreeWidgetItem] = {}
        for step in steps:
            cells = [step.operation, step.object_name, *(format_value(v) for v in (step.cost, step.cardinality, step.bytes)), step.predicates]
            item = QTreeWidgetItem(cells)
            item.setToolTip(5, step.predicates)
            if "TABLE ACCESS FULL" in step.operation or "CARTESIAN" in step.operation:
                item.setIcon(0, icons.icon("warning", "warning"))
            for column in (2, 3, 4):
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight)
            items[step.id] = item
            parent = items.get(step.parent)
            parent.addChild(item) if parent else tree.addTopLevelItem(item)
        tree.expandAll()
        for column in range(5):
            tree.resizeColumnToContents(column)
        plain = QPlainTextEdit(text, readOnly=True)
        plain.setFont(theme.monospace(10))
        plain.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.addTab(tree, "Cây")
        self.addTab(plain, "DBMS_XPLAN")


class ProgramWindow(WorkWindow):
    """Sửa và biên dịch package, procedure, function, trigger, type."""

    icon_name = "program"
    compiled = pyqtSignal()

    def __init__(self, workspace, completer, title: str) -> None:
        super().__init__(workspace, completer, title)
        self._originals: dict[tuple[str, str, str], str] = {}   # mã trên DB lúc mở
        self._home: tuple[str, str] | None = None       # mã này đọc từ schema, database nào
        self._home_title = ""
        self.object: tuple[str, str] | None = None      # (schema, tên) nếu mở từ database
        self._may_lose = False      # người dùng đã đồng ý ghi � đè lên các byte hỏng
        self.parts = QTabWidget()
        self.parts.setDocumentMode(True)
        self.parts.currentChanged.connect(lambda _: self.state_changed.emit())
        self.errors = QListWidget()
        self.errors.setIconSize(QSize(18, 18))
        self.errors.itemActivated.connect(self._jump)
        self.errors.itemClicked.connect(self._jump)
        self.status = QLabel("F8 để biên dịch")
        self.status.setWordWrap(True)
        self.status.setContentsMargins(10, 5, 10, 5)
        bottom = QWidget()
        box = QVBoxLayout(bottom)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self.status)
        box.addWidget(self.errors, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 8, 8)
        layout.addWidget(stack((self.parts, 560), (bottom, 130)))

    @property
    def session(self) -> Session | None:
        return self.workspace.util

    @property
    def can_run(self) -> bool:
        return bool(self.panes)     # mã nguồn còn đang tải thì chưa có gì để chạy hay lưu

    can_save = can_run

    @property
    def pane(self) -> EditorPane:
        return self.parts.currentWidget() or self.panes[0]

    @property
    def from_elsewhere(self) -> bool:
        """Mã đọc từ một database hoặc schema khác với kết nối hiện tại."""
        return self._home is not None and self._home != self.workspace.target

    @property
    def tab_title(self) -> str:
        return f"{self.title} ({self._home_title})" if self.from_elsewhere else self.title

    def shows(self, target: DbObject) -> bool:
        return self.object == (target.owner, target.name) and not self.from_elsewhere

    def add_part(self, label: str, text: str, saved: bool = True) -> EditorPane:
        pane = self.new_pane()
        pane.editor.set_source(text)
        pane.editor.setModified(not saved)
        self.parts.addTab(pane, label)
        self.parts.tabBar().setVisible(self.parts.count() > 1)
        return pane

    def open_file(self, path: str) -> None:
        self.add_part("Mã nguồn", "")
        super().open_file(path)

    def load_object(self, target: DbObject) -> None:
        kinds = [target.type]
        if target.type in ("PACKAGE", "TYPE"):
            kinds.append(f"{target.type} BODY")
        self.title, self.object = target.name, (target.owner, target.name)
        self._home, self._home_title = self.workspace.target, self.workspace.profile.title
        self.status.setText("Đang tải mã nguồn…")

        def job(connection):
            return [(kind, dictionary.source(connection, target.owner, target.name, kind)) for kind in kinds]

        def done(sources) -> None:
            for kind, source in sources:
                if not source:
                    continue
                self._originals[(target.owner, target.name, kind)] = source
                label = "Body" if kind.endswith("BODY") else "Spec"
                pane = self.add_part(label, to_create(source, target.owner, self.workspace.user))
                if dictionary.is_wrapped(source):
                    pane.editor.setReadOnly(True)
            if not self.panes:
                self.add_part("Mã nguồn", "")
                self._say(f"Không đọc được mã nguồn của {target.owner}.{target.name}: thiếu quyền hoặc không tồn tại.", "warning")
            else:
                if any(dictionary.is_wrapped(source) for _, source in sources):
                    self._say("Mã đã bị mã hóa (wrapped), chỉ xem được.", "muted")
                elif any(BROKEN in source for _, source in sources):
                    self._say(f"Mã trên database có ký tự hỏng, đang hiện là {BROKEN}. Hãy gõ lại các chỗ đó trước khi biên dịch.", "warning")
                else:
                    self._say("F8 để biên dịch", "muted")
                self.parts.setCurrentIndex(self.parts.count() - 1)
                self.editor.setFocus()
            self.title_changed.emit()

        self.workspace.util.submit(job, done, lambda e: self._load_failed(e), self)

    def _load_failed(self, error: Exception) -> None:
        self.add_part("Mã nguồn", "")
        self._say(explained(error), "error")

    def _say(self, text: str, tone: str = "text") -> None:
        theme.set_tone(self.status, tone)
        self.status.setText(text)

    def file_text(self) -> str:
        texts = [pane.editor.text().rstrip() for pane in self.panes]
        if len(texts) == 1:
            return texts[0] + "\n"
        return "".join(f"{text}\n/\n" for text in texts if text)

    # Biên dịch

    def execute(self) -> None:
        self.compile()

    def _agrees_to_move(self) -> bool:
        """Mã mở từ database khác thì phải hỏi, kẻo đổi kết nối xong lại biên dịch nhầm chỗ."""
        here = self.workspace.profile.title
        if self.from_elsewhere:
            if choose(
                self, "Khác kết nối", f"Mã này mở từ {self._home_title}, còn đang kết nối tới {here}.", [f"Biên dịch vào {here}"],
                f"Bản đang có trên {here}, nếu có, sẽ bị ghi đè.", careful=True,
            ) != 0:
                return False
            self._home, self._home_title = self.workspace.target, here
            self._originals.clear()
            self.title_changed.emit()
        return True

    def _agrees_to_lose(self, text: str) -> bool:
        """Byte hỏng đã thành � từ lúc đọc, nên biên dịch lại là mất bản gốc. Mỗi cửa sổ chỉ hỏi một lần."""
        if not self._may_lose and BROKEN in text and any(BROKEN in source for source in self._originals.values()):
            self._may_lose = choose(
                self, "Mã có ký tự hỏng", f"Mã này còn {text.count(BROKEN)} ký tự hỏng, đang hiện là {BROKEN}.", ["Vẫn biên dịch"],
                f"Biên dịch sẽ ghi {BROKEN} đè lên bản trên database. Hủy nếu muốn gõ lại cho đúng trước.", careful=True,
            ) == 0
            return self._may_lose
        return True

    def compile(self, overwrite: bool = False) -> None:
        if not self.panes or not self.ready(self.session):
            return
        if self.workspace.read_only:
            self._say(READ_ONLY_MESSAGE, "error")
            return
        pane = self.pane
        text = pane.editor.text()
        statements = [s for s in splitter.split(text) if s.kind != SQLPLUS]
        headers = [splitter.parse_unit(s.text) if s.is_create_unit else None for s in statements]
        if not statements or not all(headers):
            self._say("Cần bắt đầu bằng CREATE [OR REPLACE] PACKAGE, PROCEDURE, FUNCTION, TRIGGER hoặc TYPE.", "warning")
            return
        if not self._agrees_to_lose(text) or not self._agrees_to_move():
            return
        user = self.workspace.user
        originals = dict(self._originals)

        def job(connection):
            """(những phần đã biên dịch, lỗi làm dừng giữa chừng nếu có)"""
            outcome = []
            for statement, header in zip(statements, headers, strict=True):
                key = (header.owner or user, header.name, header.type)
                try:
                    if not overwrite and key in originals and dictionary.source(connection, *key) != originals[key]:
                        raise SourceChanged(f"{key[0]}.{key[1]}")
                    executor.execute(connection, statement.text, DDL)
                    rows = dictionary.compile_errors(connection, *key)
                    outcome.append((key, statement, rows, dictionary.source(connection, *key)))
                except Exception as error:
                    problem = connection.convert_error(error)
                    if errors.is_connection_lost(str(problem)):
                        raise problem from None
                    return outcome, problem
            return outcome, None

        def done(result) -> None:
            outcome, problem = result
            self.set_running(False)
            if outcome:
                self._show_outcome(pane, text, outcome, whole=problem is None)
            if problem:
                failed(problem)

        def failed(error: Exception) -> None:
            self.set_running(False)
            if isinstance(error, SourceChanged):
                self._say(f"Chưa biên dịch {error}: mã trên database đã đổi từ lúc mở.", "warning")
                if choose(
                    self, "Mã trên database đã đổi", f"{error} đã được người khác biên dịch lại từ lúc mở.",
                    ["Ghi đè"], "Hủy, rồi mở lại đối tượng nếu muốn xem bản mới trước.",
                ) == 0:
                    self.compile(overwrite=True)
                return
            self._say(explained(error), "error")

        pane.editor.clear_errors()
        self.errors.clear()
        self._say("Đang biên dịch…", "muted")
        self.set_running(True)
        self.session.submit(job, done, failed, self)

    def _show_outcome(self, pane: EditorPane, text: str, outcome, whole: bool) -> None:
        """``whole``: mọi câu trong ô soạn thảo đều đã chạy."""
        found = []
        for key, statement, rows, source in outcome:
            self._originals[key] = source
            line, column = line_col(text, statement.start)
            found += errors.map_compile_errors(statement.text, line, column, rows)
        for item in found:
            entry = QListWidgetItem(f"Dòng {item.line + 1}, cột {item.column + 1}:  {item.message}")
            tone = "warning" if item.is_warning else "error"
            entry.setIcon(icons.icon(tone, tone))
            entry.setData(Qt.ItemDataRole.UserRole, (pane, item))
            self.errors.addItem(entry)
            pane.editor.show_error(item.line, item.column, item.message)
        real = [item for item in found if not item.is_warning]
        names = ", ".join(f"{key[2].lower()} {key[1]}" for key, *_ in outcome)
        if real:
            self._say(f"{names}: {len(real)} lỗi biên dịch", "error")
            pane.editor.go_to(real[0].line, real[0].column)
        else:
            extra = f", {len(found)} cảnh báo" if found else ""
            self._say(f"Đã biên dịch {names}{extra}", "success")
            if self.path is None and whole:
                pane.editor.setModified(False)
        self.compiled.emit()

    def _jump(self, entry: QListWidgetItem) -> None:
        pane, item = entry.data(Qt.ItemDataRole.UserRole)
        self.parts.setCurrentWidget(pane)
        pane.editor.go_to(item.line, item.column)


class TestWindow(WorkWindow):
    """Chạy một khối PL/SQL có biến bind."""

    __test__ = False    # để pytest không nhầm là lớp test
    icon_name = "test"
    _TYPES = ("VARCHAR2", "NUMBER", "DATE", "CLOB", "CURSOR")

    def __init__(self, workspace, completer, title: str, text: str = "BEGIN\n  NULL;\nEND;\n",
                 binds: list[TestBind] | None = None) -> None:
        super().__init__(workspace, completer, title)
        pane = self.new_pane()
        self.editor.set_source(text)
        self.binds = QTableWidget(0, 3)
        self.binds.setHorizontalHeaderLabels(["Biến", "Kiểu", "Giá trị (để trống = NULL)"])
        self.binds.verticalHeader().hide()
        self.binds.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.binds.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.binds.setColumnWidth(0, 190)
        self.binds.setColumnWidth(1, 120)
        self.output = MessageLog()
        self.output.setFont(theme.monospace(workspace.settings.font_size))
        self.log = MessageLog()
        self.results = QTabWidget()
        self.results.setDocumentMode(True)
        self.results.addTab(self.output, "Output")
        self.results.addTab(self.log, "Thông báo")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 8, 8)
        layout.addWidget(stack((pane, 330), (self.binds, 170), (self.results, 220)))
        for bind in binds or []:
            self._add_bind(bind.name, bind.type)
        self.editor.textChanged.connect(self._sync_binds)
        self._sync_binds()

    def _add_bind(self, name: str, kind: str = "VARCHAR2", value: str = "") -> None:
        row = self.binds.rowCount()
        self.binds.insertRow(row)
        cell = QTableWidgetItem(name.lower())
        cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.binds.setItem(row, 0, cell)
        types = QComboBox()
        types.addItems(self._TYPES)
        types.setCurrentText(kind)
        self.binds.setCellWidget(row, 1, types)
        self.binds.setItem(row, 2, QTableWidgetItem(value))

    def _names(self) -> list[str]:
        return [self.binds.item(row, 0).text().upper() for row in range(self.binds.rowCount())]

    def _sync_binds(self) -> None:
        """Giữ bảng biến khớp với các :ten có trong khối lệnh."""
        wanted = variables.find_binds(self.editor.text())
        for row in reversed(range(self.binds.rowCount())):
            if self._names()[row] not in wanted:
                self.binds.removeRow(row)
        known = self._names()
        for name in wanted:
            if name not in known:
                self._add_bind(name)

    def current_binds(self) -> list[Bind]:
        return [
            Bind(name, self.binds.cellWidget(row, 1).currentText(), self.binds.item(row, 2).text())
            for row, name in enumerate(self._names())
        ]

    def execute(self) -> None:
        if not self.ready(self.session):
            return
        if self.workspace.read_only:
            self.log.write(READ_ONLY_MESSAGE, "error")
            self.results.setCurrentWidget(self.log)
            return
        text = self.editor.text()
        statements = splitter.split(text)
        if len(statements) != 1 or statements[0].kind != PLSQL:
            self.log.write("Cửa sổ Test chạy đúng một khối BEGIN … END;", "warning")
            self.results.setCurrentWidget(self.log)
            return
        statement = statements[0]
        binds = self.current_binds()
        page = self.workspace.settings.page_size
        self.editor.clear_errors()
        self.output.clear()
        while self.results.count() > 2:
            grid = self.results.widget(2)
            self.results.removeTab(2)
            grid.release()
            grid.deleteLater()
        self.set_running(True)

        def done(result: Result) -> None:
            self.set_running(False)
            self._show(result)

        def failed(error: Exception) -> None:
            self.set_running(False)
            self.log.write(explained(error), "error")
            show_early_output(error, self.output, self.log)
            self.results.setCurrentWidget(self.log)
            located = errors.on_screen(errors.block_errors(str(error), 0), statement, lambda offset: line_col(text, offset))
            for item in located:
                self.editor.show_error(item.line, item.column)
            if located:
                self.editor.go_to(located[0].line, located[0].column)

        self.session.submit(
            lambda c: executor.execute(c, statement.text, PLSQL, page=page, binds=binds), done, failed, self
        )

    def _show(self, result: Result) -> None:
        for line in result.output:
            self.output.write(line, stamp=False)
        self.log.write(f"Chạy xong, {result.elapsed:.3f} giây", "success")
        self.results.setCurrentWidget(self.output if result.output else self.log)
        for row, name in enumerate(self._names()):
            value = result.binds.get(name)
            if isinstance(value, RowSet):
                grid = ResultGrid(value, self.session, page=self.workspace.settings.page_size)
                grid.message.connect(lambda text: self.log.write(text))
                grid.state_changed.connect(self.state_changed)
                self.results.addTab(grid, name.lower())
                self.results.setCurrentWidget(grid)
            else:
                self.binds.item(row, 2).setText(format_value(value))

    def release(self) -> None:
        for index in range(2, self.results.count()):
            self.results.widget(index).release()
