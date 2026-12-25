"""Trình soạn thảo SQL/PLSQL dựa trên QScintilla."""

from __future__ import annotations

import re

from PyQt6.Qsci import QsciLexerSQL, QsciScintilla
from PyQt6.QtCore import QEvent, QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QInputMethodEvent, QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QToolButton,
    QVBoxLayout, QWidget,
)

from . import icons, theme
from .widgets import label

KEYWORDS = """
access add all alter and any array as asc at audit authid begin between body bulk by call cascade case
check close cluster collect column comment commit compress connect connect_by_root constant constraint
continue create cross current cursor cycle day declare default deferrable deferred definer delete desc
deterministic directory distinct drop each editionable else elsif end escape exception exclusive execute
exists exit external fetch final first following for forall force foreign found from full function global
goto grant group grouping having hour identified if immediate in increment index indicator inner insert
instantiable instead intersect interval into is isolation java join key language last lateral left level
library like limit limited link lock log loop materialized matched maxvalue member merge minus minute
minvalue mode modify month multiset natural new next no nocache nocopy nocycle noncompress noneditionable
not notfound nowait null nulls object of offset old on online only open option or order others out outer
over overriding package parallel parallel_enable partition percent pipe pipelined pivot pls_integer
pragma preceding prior privileges procedure public raise range record ref references referencing rename
replace restrict result_cache return returning reverse revoke right role rollback row rows savepoint
schema second segment select self sequence serially_reusable session set share siblings size skip some
sql start statement static storage subtype successful synonym sysdate system table tablespace temporary
then timestamp to transaction trigger truncate type unbounded under union unique unlimited unpivot until
update use user using validate values varying view when whenever where while with within without work
write wrapped year zone autonomous_transaction exception_init rowcount isopen rowtype
"""
BUILTINS = """
binary_double binary_float binary_integer blob boolean char clob date float integer long nchar nclob number
nvarchar2 raw real rowid sys_refcursor varchar varchar2
abs add_months ascii avg cast ceil chr coalesce concat count decode dense_rank dump empty_blob empty_clob
extract first_value floor greatest initcap instr lag last_day last_value lead least length listagg lower
lpad ltrim max median min mod months_between nvl nvl2 power rank ratio_to_report regexp_count regexp_instr
regexp_like regexp_replace regexp_substr round row_number rpad rtrim sign sqlcode sqlerrm sqrt stddev
substr sum sys_connect_by_path sys_context systimestamp to_char to_clob to_date to_number to_timestamp
translate trim trunc uid upper userenv variance xmlagg xmlelement xmlforest xmltype
dbms_output put_line raise_application_error no_data_found too_many_rows dup_val_on_index
value_error zero_divide invalid_cursor invalid_number rownum true false
"""
_WORDS = sorted({*KEYWORDS.split(), *BUILTINS.split()})
_STYLE_BUILTIN = 16
_STYLE_Q_STRING = 24
_STYLE_NOTE = 63        # ghi chú lỗi; xin QsciStyle mới cho mỗi ghi chú thì cả ứng dụng chỉ được 24 lần
_ERROR_MARKER = 1
_ERROR_INDICATOR = 8


def keyword_matches(prefix: str) -> list[str]:
    prefix = prefix.lower()
    return [word.upper() for word in _WORDS if word.startswith(prefix)]


class _Lexer(QsciLexerSQL):
    def keywords(self, group: int) -> str | None:
        return {1: KEYWORDS, 2: BUILTINS, 4: "prompt spool whenever define undefine"}.get(group)


class SqlEditor(QsciScintilla):
    """Ô soạn thảo. Vị trí đưa ra ngoài luôn tính theo ký tự, không theo byte."""

    completion_wanted = pyqtSignal(bool)    # True: người dùng chủ động gọi (Ctrl+Space)
    zoom_wanted = pyqtSignal(int)

    def __init__(self, font_size: int = 11, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setUtf8(True)
        self.setEolMode(QsciScintilla.EolMode.EolUnix)
        self.setTabWidth(2)
        self.setIndentationsUseTabs(False)
        self.setAutoIndent(True)
        self.setBackspaceUnindents(True)
        self.setBraceMatching(QsciScintilla.BraceMatch.SloppyBraceMatch)
        self.setCaretLineVisible(True)
        self.setScrollWidth(1)
        self.setScrollWidthTracking(True)
        self.setFolding(QsciScintilla.FoldStyle.PlainFoldStyle, 2)
        self.setMarginType(0, QsciScintilla.MarginType.NumberMargin)
        self.setMarginType(1, QsciScintilla.MarginType.SymbolMargin)
        self.setMarginWidth(1, 6)
        self.setMarginMarkerMask(1, 1 << _ERROR_MARKER)
        self.markerDefine(QsciScintilla.MarkerSymbol.FullRectangle, _ERROR_MARKER)
        self.indicatorDefine(QsciScintilla.IndicatorStyle.SquiggleIndicator, _ERROR_INDICATOR)
        self.setAnnotationDisplay(QsciScintilla.AnnotationDisplay.AnnotationIndented)
        for key in ("L", "D", "T", "U"):   # dành các phím này cho menu của ứng dụng
            self.SendScintilla(self.SCI_CLEARCMDKEY, ord(key) + (self.SCMOD_CTRL << 16))
        self._font_size = font_size
        self._notes: dict[int, str] = {}    # ghi chú lỗi theo dòng; annotation() của QScintilla 2.14 trả về rác
        self.apply_theme()
        theme.notifier.changed.connect(self.apply_theme)
        self.popup = CompletionPopup(self)
        self.linesChanged.connect(self._fit_line_numbers)
        self.SCN_CHARADDED.connect(self._char_added)

    # Giao diện

    def apply_theme(self) -> None:
        colors = theme.current()
        font = theme.monospace(self._font_size)
        lexer = _Lexer(self)
        lexer.setDefaultFont(font)
        lexer.setDefaultColor(QColor(colors.text))
        lexer.setDefaultPaper(QColor(colors.surface))
        lexer.setFont(font)
        lexer.setPaper(QColor(colors.surface))
        lexer.setColor(QColor(colors.text))
        lexer.setFoldComments(True)
        lexer.setFoldCompact(False)
        style = QsciLexerSQL
        for color, styles in {
            colors.keyword: (style.Keyword,),
            colors.string: (style.SingleQuotedString, style.DoubleQuotedString),
            colors.number: (style.Number,),
            colors.comment: (style.Comment, style.CommentLine, style.CommentDoc, style.CommentLineHash),
            colors.muted: (style.PlusKeyword, style.PlusPrompt, style.PlusComment),
        }.items():
            for item in styles:
                lexer.setColor(QColor(color), item)
        if old := self.lexer():
            old.deleteLater()
        self.setLexer(lexer)
        for number, color, paper, size in (
            (_STYLE_BUILTIN, colors.builtin, colors.surface, self._font_size),
            (_STYLE_Q_STRING, colors.string, colors.surface, self._font_size),
            (_STYLE_NOTE, colors.error, colors.error_soft, self._font_size - 1),
        ):
            self.SendScintilla(self.SCI_STYLESETFORE, number, QColor(color))
            self.SendScintilla(self.SCI_STYLESETBACK, number, QColor(paper))
            self.SendScintilla(self.SCI_STYLESETFONT, number, font.family().encode())
            self.SendScintilla(self.SCI_STYLESETSIZE, number, size)
        self.setCaretForegroundColor(QColor(colors.text))
        self.setCaretLineBackgroundColor(QColor(colors.caret_line))
        self.setSelectionBackgroundColor(QColor(colors.selection))
        self.resetSelectionForegroundColor()
        self.setMarginsBackgroundColor(QColor(colors.surface))
        self.setMarginsForegroundColor(QColor(colors.muted))
        self.setMarginsFont(font)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFoldMarginColors(QColor(colors.surface), QColor(colors.surface))
        for marker in range(self.SC_MARKNUM_FOLDEREND, self.SC_MARKNUM_FOLDEROPEN + 1):
            self.SendScintilla(self.SCI_MARKERSETFORE, marker, QColor(colors.surface))
            self.SendScintilla(self.SCI_MARKERSETBACK, marker, QColor(colors.muted))
        self.setMatchedBraceBackgroundColor(QColor(colors.selection))
        self.setMatchedBraceForegroundColor(QColor(colors.text))
        self.setUnmatchedBraceForegroundColor(QColor(colors.error))
        self.setUnmatchedBraceBackgroundColor(QColor(colors.surface))
        self.setMarkerBackgroundColor(QColor(colors.error), _ERROR_MARKER)
        self.setIndicatorForegroundColor(QColor(colors.error), _ERROR_INDICATOR)
        self._fit_line_numbers()

    def set_font_size(self, size: int) -> None:
        self._font_size = size
        self.apply_theme()

    def _fit_line_numbers(self) -> None:
        self.setMarginWidth(0, "0" * (max(3, len(str(self.lines()))) + 1))

    # Văn bản và vị trí

    def set_source(self, text: str) -> None:
        self.setText(text.replace("\r\n", "\n").replace("\r", "\n"))
        self._notes.clear()
        self.setModified(False)
        self.SendScintilla(self.SCI_EMPTYUNDOBUFFER)

    def cursor_offset(self) -> int:
        return len(self._bytes_before(self.SendScintilla(self.SCI_GETCURRENTPOS)).decode("utf-8", "replace"))

    def _bytes_before(self, position: int) -> bytes:
        return bytes(self.bytes(0, position)).rstrip(b"\0") if position else b""

    def selection_offsets(self) -> tuple[int, int] | None:
        if not self.hasSelectedText():
            return None
        start = self.SendScintilla(self.SCI_GETSELECTIONSTART)
        first = len(self._bytes_before(start).decode("utf-8", "replace"))
        return first, first + len(self.selectedText())

    def go_to(self, line: int, column: int = 0, focus: bool = True) -> None:
        line = max(0, min(line, self.lines() - 1))
        self.setCursorPosition(line, min(column, max(0, self.lineLength(line))))
        self.ensureLineVisible(line)
        self.setFirstVisibleLine(max(0, self.SendScintilla(self.SCI_VISIBLEFROMDOCLINE, line) - 8))
        if focus:
            self.setFocus()

    def insert_at_cursor(self, text: str) -> None:
        self.replaceSelectedText(text) if self.hasSelectedText() else self._insert(text)
        self.setFocus()

    def _insert(self, text: str) -> None:
        line, column = self.getCursorPosition()
        self.insert(text)
        self.setCursorPosition(line, column + len(text)) if "\n" not in text else None

    # Lỗi

    def clear_errors(self) -> None:
        self.markerDeleteAll(_ERROR_MARKER)
        self.clearAnnotations()
        self._notes.clear()
        last = self.lines() - 1
        self.clearIndicatorRange(0, 0, last, self.lineLength(last), _ERROR_INDICATOR)

    def show_error(self, line: int, column: int | None, message: str = "") -> None:
        """Đánh dấu một lỗi: vạch đỏ ở lề, gạch chân từ bị lỗi và ghi chú dưới dòng."""
        line = max(0, min(line, self.lines() - 1))
        self.markerAdd(line, _ERROR_MARKER)
        content = self.text(line).rstrip("\n")
        if column is not None and content.strip():
            start = min(column, len(content) - 1)
            end = start + 1
            while end < len(content) and (content[end].isalnum() or content[end] in "_$#"):
                end += 1
            self.fillIndicatorRange(line, start, line, end, _ERROR_INDICATOR)
        if message:
            self._notes[line] = f"{self._notes[line]}\n{message}" if line in self._notes else message
            self.annotate(line, self._notes[line], _STYLE_NOTE)

    def note(self, line: int) -> str:
        """Ghi chú lỗi đang hiện dưới một dòng."""
        return self._notes.get(line, "")

    # Sửa

    def toggle_comment(self) -> None:
        if self.hasSelectedText():
            first, _, last, end_column = self.getSelection()
            last -= 1 if end_column == 0 and last > first else 0
        else:
            first = last = self.getCursorPosition()[0]
        lines = [self.text(number).rstrip("\n") for number in range(first, last + 1)]
        filled = [line for line in lines if line.strip()]
        remove = bool(filled) and all(line.lstrip().startswith("--") for line in filled)
        if remove:
            lines = [re.sub(r"^(\s*)-- ?", r"\1", line) for line in lines]
        else:
            lines = [f"-- {line}" if line.strip() else line for line in lines]
        self.setSelection(first, 0, last, len(self.text(last).rstrip("\n")))
        self.replaceSelectedText("\n".join(lines))
        self.setSelection(first, 0, last, len(lines[-1]))

    def change_case(self, upper: bool) -> None:
        if self.hasSelectedText():
            selection = self.getSelection()
            text = self.selectedText()
            self.replaceSelectedText(text.upper() if upper else text.lower())
            self.setSelection(*selection)

    def duplicate_line(self) -> None:
        self.SendScintilla(self.SCI_LINEDUPLICATE)

    # Gõ phím và gợi ý

    def _char_added(self, code: int) -> None:
        self._offer_completion(chr(code))

    def _offer_completion(self, typed: str) -> None:
        if typed and (typed[-1] == "." or typed[-1].isalnum() or typed[-1] in "_$#"):
            self.completion_wanted.emit(False)
        else:
            self.popup.hide()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.popup.isVisible() and self.popup.handle_key(event):
            return
        if event.key() == Qt.Key.Key_Space and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self.completion_wanted.emit(True)
            return
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and self.popup.isVisible():
            self.completion_wanted.emit(False)

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        """QScintilla bỏ qua yêu cầu thay chữ vừa gõ, mà Unikey cần để đổi "viet" thành "việt"."""
        if event.replacementLength() > 0:
            super().inputMethodEvent(QInputMethodEvent())   # gỡ phần đang gõ dở
            line, column = self.getCursorPosition()
            start = max(0, column + event.replacementStart())
            self.setSelection(line, start, line, start + event.replacementLength())
            self.removeSelectedText()
            plain = QInputMethodEvent(event.preeditString(), event.attributes())
            plain.setCommitString(event.commitString())
            super().inputMethodEvent(plain)
        else:
            super().inputMethodEvent(event)
        if event.commitString():
            self._offer_completion(event.commitString())

    def inputMethodQuery(self, query: Qt.InputMethodQuery):
        """QScintilla trả vị trí theo byte nên sai khi dòng có chữ có dấu."""
        kind = Qt.InputMethodQuery
        if query in (kind.ImCursorPosition, kind.ImAnchorPosition, kind.ImSurroundingText):
            line, column = self.getCursorPosition()
            content = self.text(line).rstrip("\n")
            if query == kind.ImSurroundingText:
                return content
            if query == kind.ImAnchorPosition and self.hasSelectedText():
                first_line, first, last_line, last = self.getSelection()
                if first_line == last_line:
                    column = first if column == last else last
            return len(content[:column].encode("utf-16-le")) // 2
        return super().inputMethodQuery(query)

    def mousePressEvent(self, event) -> None:
        self.popup.hide()
        super().mousePressEvent(event)

    def focusOutEvent(self, event) -> None:
        self.popup.hide()
        super().focusOutEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_wanted.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            self.popup.hide()
            super().wheelEvent(event)

    def event(self, event: QEvent) -> bool:
        # Nhường các phím tắt có Ctrl của menu, nếu không QScintilla sẽ giữ lại.
        if event.type() == QEvent.Type.ShortcutOverride and self.popup.isVisible():
            if event.key() == Qt.Key.Key_Escape:
                event.accept()
                return True
        return super().event(event)

    def complete(self, prefix_length: int, text: str) -> None:
        line, column = self.getCursorPosition()
        self.setSelection(line, column - prefix_length, line, column)
        self.replaceSelectedText(text)


class CompletionPopup(QListWidget):
    """Danh sách gợi ý. Là widget con của ô soạn thảo nên luôn đúng chỗ trên Wayland."""

    def __init__(self, editor: SqlEditor) -> None:
        super().__init__(editor)
        self._editor = editor
        self._prefix_length = 0
        self.setObjectName("popup")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.itemClicked.connect(lambda _: self.accept())
        self.hide()

    def show_items(self, prefix_length: int, items: list[tuple[str, str, str]]) -> None:
        """items: [(chữ sẽ chèn, ghi chú, loại đối tượng)]"""
        self.clear()
        if not items:
            self.hide()
            return
        self._prefix_length = prefix_length
        self.setFont(theme.monospace(self._editor._font_size))
        for text, note, kind in items:
            item = QListWidgetItem(f"{text}   {note}" if note else text)
            item.setData(Qt.ItemDataRole.UserRole, text)
            if kind:
                item.setIcon(icons.object_icon(kind))
            self.addItem(item)
        self.setCurrentRow(0)
        self._place()

    def _place(self) -> None:
        editor = self._editor
        position = editor.SendScintilla(editor.SCI_GETCURRENTPOS)
        line = editor.SendScintilla(editor.SCI_LINEFROMPOSITION, position)
        height = editor.SendScintilla(editor.SCI_TEXTHEIGHT, line)
        x = editor.SendScintilla(editor.SCI_POINTXFROMPOSITION, 0, position)
        y = editor.SendScintilla(editor.SCI_POINTYFROMPOSITION, 0, position)
        rows = min(self.count(), 10)
        size_height = rows * max(self.sizeHintForRow(0), 18) + 4
        width = min(max(self.sizeHintForColumn(0) + 34, 180), max(180, editor.width() - 20))
        origin = editor.viewport().mapTo(editor, QPoint(0, 0))
        left = max(0, min(origin.x() + x, editor.width() - width - 14))
        top = origin.y() + y + height + 2
        if top + size_height > editor.height() and origin.y() + y > size_height:
            top = origin.y() + y - size_height - 2
        self.setGeometry(left, top, width, size_height)
        self.show()
        self.raise_()

    def handle_key(self, event: QKeyEvent) -> bool:
        key = event.key()
        moves = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1, Qt.Key.Key_PageDown: 9, Qt.Key.Key_PageUp: -9}
        if key in moves:
            self.setCurrentRow(max(0, min(self.count() - 1, self.currentRow() + moves[key])))
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
            self.accept()
        elif key == Qt.Key.Key_Escape:
            self.hide()
        else:
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
                self.hide()
            return False
        return True

    def accept(self) -> None:
        item = self.currentItem()
        self.hide()
        if item:
            self._editor.complete(self._prefix_length, item.data(Qt.ItemDataRole.UserRole))


class EditorPane(QWidget):
    """Ô soạn thảo kèm thanh tìm và thay thế."""

    def __init__(self, font_size: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.editor = SqlEditor(font_size, self)
        self.bar = QWidget(self)
        self.query = QLineEdit(placeholderText="Tìm")
        self.query.addAction(icons.icon("search", "muted"), QLineEdit.ActionPosition.LeadingPosition)
        self.replacement = QLineEdit(placeholderText="Thay bằng")
        self.case = QCheckBox("Phân biệt hoa thường")
        self.message = label(tone="muted")
        layout = QHBoxLayout(self.bar)
        layout.setContentsMargins(8, 6, 6, 5)
        layout.addWidget(self.query, 2)
        layout.addWidget(self._button("Tìm ngược", lambda: self.find(False), "up"))
        layout.addWidget(self._button("Tìm tiếp (F3)", lambda: self.find(True), "down"))
        layout.addWidget(self.replacement, 2)
        layout.addWidget(self._button("Thay", self.replace_one))
        layout.addWidget(self._button("Thay hết", self.replace_all))
        layout.addWidget(self.case)
        layout.addWidget(self.message, 1)
        layout.addWidget(self._button("Đóng (Esc)", self.hide_bar, "close"))
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self.editor, 1)
        box.addWidget(self.bar)
        self.bar.hide()
        self.query.returnPressed.connect(lambda: self.find(True))
        self.replacement.returnPressed.connect(self.replace_one)
        QShortcut(QKeySequence("Escape"), self.bar, self.hide_bar, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.setFocusProxy(self.editor)

    @staticmethod
    def _button(text: str, action, icon: str = "") -> QToolButton:
        button = QToolButton(toolTip=text) if icon else QToolButton(text=text)
        if icon:
            button.setIcon(icons.icon(icon))
        button.clicked.connect(lambda: action())
        return button

    def open_bar(self) -> None:
        selected = self.editor.selectedText()
        if selected and "\n" not in selected:
            self.query.setText(selected)
        self.message.clear()
        self.bar.show()
        self.query.setFocus()
        self.query.selectAll()

    def hide_bar(self) -> None:
        self.bar.hide()
        self.editor.setFocus()

    def find(self, forward: bool = True) -> bool:
        text = self.query.text()
        if not text:
            return False
        if forward:
            line, column = self.editor.getCursorPosition()
        else:
            line, column = self.editor.getSelection()[:2] if self.editor.hasSelectedText() else self.editor.getCursorPosition()
        found = self.editor.findFirst(text, False, self.case.isChecked(), False, True, forward, line, column)
        self.message.setText("" if found else "Không tìm thấy")
        return found

    def replace_one(self) -> None:
        selected, wanted = self.editor.selectedText(), self.query.text()
        same = selected == wanted if self.case.isChecked() else selected.lower() == wanted.lower()
        if selected and same:
            self.editor.replaceSelectedText(self.replacement.text())
        self.find(True)

    def replace_all(self) -> None:
        text = self.query.text()
        if not text:
            return
        if self.editor.isReadOnly():
            self.message.setText("Ô này chỉ xem, không sửa được")
            return
        count = 0
        self.editor.beginUndoAction()
        found = self.editor.findFirst(text, False, self.case.isChecked(), False, False, True, 0, 0)
        while found:
            self.editor.replaceSelectedText(self.replacement.text())
            count += 1
            line, column = self.editor.getCursorPosition()
            found = self.editor.findFirst(text, False, self.case.isChecked(), False, False, True, line, column)
        self.editor.endUndoAction()
        self.message.setText(f"Đã thay {count} chỗ")

