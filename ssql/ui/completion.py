"""Gợi ý từ khóa, tên bảng, tên cột và thủ tục trong package."""

from __future__ import annotations

from PyQt6 import sip

from ..core import context
from ..db import dictionary
from .editor import SqlEditor, keyword_matches
from .workspace import Workspace

_NEARBY = 20_000    # chỉ xét câu lệnh quanh con trỏ để không chậm với file lớn
_MIN_PREFIX = 3
_MAX_ITEMS = 200
Item = tuple[str, str, str]


def members_of(connection, user: str, parts: list[str]) -> list[Item]:
    """Những gì đứng được sau dấu chấm: cột, thủ tục, hoặc đối tượng của schema."""
    owner, name = (parts[-2], parts[-1]) if len(parts) > 1 else (user, parts[-1])
    found = dictionary.resolve(connection, owner, name)
    if found and found.type in ("TABLE", "VIEW", "MATERIALIZED VIEW"):
        return [(c.name, c.type, "") for c in dictionary.columns(connection, found.owner, found.name)]
    if found and found.type in ("PACKAGE", "TYPE"):
        return [(item, "", "PROCEDURE") for item in dictionary.package_members(connection, found.owner, found.name)]
    if found and found.type == "SEQUENCE":
        return [("NEXTVAL", "", ""), ("CURRVAL", "", "")]
    return []


class Completer:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self._cache: dict[tuple, list[Item]] = {}
        self._loading: set[tuple] = set()
        workspace.connected.connect(self.clear)

    def clear(self) -> None:
        # Thay bằng cái mới chứ không xóa: câu trả lời của kết nối cũ về muộn sẽ rơi vào cái cũ.
        self._cache, self._loading = {}, set()

    def attach(self, editor: SqlEditor) -> None:
        editor.completion_wanted.connect(lambda forced: self.suggest(editor, forced))

    def suggest(self, editor: SqlEditor, forced: bool) -> None:
        if not forced and not self.workspace.settings.auto_complete:
            return
        text, offset = editor.text(), editor.cursor_offset()
        qualifiers, prefix = context.word_before(text, offset)
        if not qualifiers and len(prefix) < (1 if forced else _MIN_PREFIX):
            editor.popup.hide()
            return
        items: list[Item] = []
        if qualifiers:
            items = self._after_dot(editor, forced, text, offset, qualifiers, prefix)
        else:
            for ref in self._nearby_refs(text, offset):
                items += self._members(editor, forced, [ref.owner, ref.name] if ref.owner else [ref.name])
            items += [(word, "", "") for word in keyword_matches(prefix)]
            items += self._names(editor, forced, self.workspace.user, prefix)
        matches = [item for item in dict.fromkeys(items) if item[0].startswith(prefix) and item[0] != prefix]
        start = offset - len(prefix)
        typed = text[max(0, start - 2) : offset]
        if typed != typed.upper() or (not prefix and typed.lower() == typed and any(map(str.isalpha, typed))):
            matches = [(text.lower(), note, kind) for text, note, kind in matches]
        editor.popup.show_items(len(prefix), matches[:_MAX_ITEMS])

    @staticmethod
    def _nearby_refs(text: str, offset: int) -> list[context.TableRef]:
        start = max(0, offset - _NEARBY)
        chunk = text[start : offset + _NEARBY]
        cursor = offset - start
        # Giới hạn trong câu lệnh hiện tại, tính theo dấu ; gần nhất hai phía.
        begin = chunk.rfind(";", 0, cursor) + 1
        end = chunk.find(";", cursor)
        return context.table_refs(chunk[begin : None if end < 0 else end])

    def _after_dot(self, editor, forced, text, offset, qualifiers, prefix) -> list[Item]:
        if len(qualifiers) == 1:
            ref = context.resolve_qualifier(qualifiers[0], self._nearby_refs(text, offset))
            if ref:
                return self._members(editor, forced, [ref.owner, ref.name] if ref.owner else [ref.name])
        items = self._members(editor, forced, qualifiers[-2:])
        if not items and len(qualifiers) == 1:
            items = self._names(editor, forced, qualifiers[0], prefix)
        return items

    def _members(self, editor, forced, parts: list[str]) -> list[Item]:
        user = self.workspace.user
        return self._cached(("member", *parts), editor, forced, lambda c: members_of(c, user, parts))

    def _names(self, editor, forced, owner: str, prefix: str) -> list[Item]:
        # Tên đã tải cho tiền tố ngắn hơn và chưa chạm giới hạn thì dùng lại được.
        for length in range(len(prefix)):
            known = self._cache.get(("name", owner, prefix[:length]))
            if known is not None and len(known) < 60:
                return known
        return self._cached(
            ("name", owner, prefix), editor, forced,
            lambda c: [(o.name, "", o.type) for o in dictionary.names_like(c, owner, prefix)],
        )

    def _cached(self, key: tuple, editor: SqlEditor, forced: bool, load) -> list[Item]:
        """Trả về ngay nếu đã có, nếu chưa thì tải nền rồi gợi ý lại."""
        if key in self._cache or not self.workspace.util or not self.workspace.util.alive:
            return self._cache.get(key, [])
        if key not in self._loading:
            cache, loading = self._cache, self._loading
            loading.add(key)

            def done(items: list[Item]) -> None:
                loading.discard(key)
                cache[key] = items
                if items and cache is self._cache and not sip.isdeleted(editor) and editor.hasFocus():
                    self.suggest(editor, forced)

            self.workspace.util.submit(load, done, lambda _: loading.discard(key))
        return []
