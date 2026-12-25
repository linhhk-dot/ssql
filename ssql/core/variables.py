"""Biến thay thế (&ten) và biến bind (:ten)."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

from .lexer import COMMENT, NUMBER, WORD, code_tokens, tokenize

_SUBSTITUTION = re.compile(r"&(&?)([^\W\d][\w$#]*|\d+)(\.?)")


@dataclass(frozen=True)
class Substitution:
    name: str       # viết hoa
    start: int
    end: int
    sticky: bool    # &&ten: nhớ giá trị cho lần sau


def find_substitutions(text: str) -> list[Substitution]:
    """Mọi chỗ dùng &ten, kể cả trong chuỗi, trừ trong chú thích."""
    comments = [(t.start, t.end) for t in tokenize(text) if t.kind == COMMENT]
    starts = [start for start, _ in comments]
    found = []
    for match in _SUBSTITUTION.finditer(text):
        nearest = bisect_right(starts, match.start()) - 1
        if nearest >= 0 and match.start() < comments[nearest][1]:
            continue
        found.append(
            Substitution(match[2].upper(), match.start(), match.end(), bool(match[1]))
        )
    return found


def unique_names(items) -> list[str]:
    return list(dict.fromkeys(item.name for item in items))


class Substituted:
    """Văn bản sau khi thay biến, giữ được ánh xạ ngược về vị trí gốc."""

    def __init__(self, text: str, values: dict[str, str]) -> None:
        pieces: list[str] = []
        self._map: list[tuple[int, int, bool]] = []  # (vị trí mới, vị trí gốc, là giá trị)
        source = target = 0
        for item in find_substitutions(text):
            if item.name not in values:
                continue
            literal = text[source : item.start]
            self._map.append((target, source, False))
            target += len(literal)
            self._map.append((target, item.start, True))
            pieces += [literal, values[item.name]]
            target += len(values[item.name])
            source = item.end
        self._map.append((target, source, False))
        pieces.append(text[source:])
        self.text = "".join(pieces)

    def original_offset(self, offset: int) -> int:
        index = bisect_right([new for new, _, _ in self._map], offset) - 1
        new, old, is_value = self._map[max(0, index)]
        return old if is_value else old + offset - new


def find_binds(text: str) -> list[str]:
    """Tên các biến bind, viết hoa, theo thứ tự xuất hiện."""
    tokens = code_tokens(text)
    names: dict[str, None] = {}
    for colon, name in zip(tokens, tokens[1:], strict=False):
        if colon.text == ":" and name.kind in (WORD, NUMBER) and name.start == colon.end:
            names[name.upper] = None
    return list(names)
