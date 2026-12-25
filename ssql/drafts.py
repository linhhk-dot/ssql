"""Bản nháp: nội dung các SQL Window chưa lưu ra file, để không mất khi thoát hay sập.

Mỗi cửa sổ ứng dụng giữ một ngăn riêng (nhap-1.json, nhap-2.json…) bằng khóa file, nên hai cửa sổ mở cùng
lúc không ghi đè nháp của nhau. Ngăn không còn ai giữ thì cửa sổ mở sau nhận hết về.
"""

from __future__ import annotations

import json
import re
import shutil
from contextlib import suppress
from itertools import count
from pathlib import Path

from . import system

Draft = dict[str, str]      # title, text


class Drafts:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._number = 0                        # ngăn của cửa sổ này; 0 là chưa có
        self._inherited: list[int] = []         # ngăn nhận về, bỏ đi khi nội dung đã nằm trong ngăn của mình
        self._locks: dict[int, int] = {}
        self._written: list[Draft] | None = None

    def take(self) -> list[Draft]:
        """Giữ một ngăn, trả về mọi bản nháp không còn cửa sổ nào giữ. Lỗi ổ đĩa là OSError."""
        self.folder.mkdir(parents=True, exist_ok=True)
        self._number = self._take_free()
        names = (re.fullmatch(r"nhap-(\d+)\.json", path.name) for path in self.folder.iterdir())
        others = sorted(int(name[1]) for name in names if name and int(name[1]) not in self._locks)
        self._inherited += [number for number in others if self._lock(number)]
        found = self._read(self._number)
        self._written = list(found)
        for number in self._inherited:
            found += [draft for draft in self._read(number) if draft not in found]
        return found

    def save(self, drafts: list[Draft]) -> None:
        """Ghi nháp của cửa sổ này; nội dung vẫn như cũ thì thôi. Lỗi ổ đĩa là OSError."""
        if not self._number:
            raise OSError("chưa mở được thư mục bản nháp")
        if drafts != self._written:
            system.write_file(self._path(self._number), json.dumps(drafts, ensure_ascii=False))
            self._written = drafts
        while self._inherited:
            number = self._inherited.pop()
            self._path(number).unlink(missing_ok=True)
            self._unlock(number)

    def close(self) -> None:
        """Nhả ngăn để cửa sổ mở sau nhận nháp."""
        for number in list(self._locks):
            self._unlock(number)
        self._number = 0

    def _path(self, number: int) -> Path:
        return self.folder / f"nhap-{number}.json"

    def _take_free(self) -> int:
        return next(number for number in count(1) if number not in self._locks and self._lock(number))

    def _read(self, number: int) -> list[Draft]:
        path = self._path(number)
        try:
            raw = json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            raw = None
        items = raw if isinstance(raw, list) else [raw]
        good = [{"title": item["title"], "text": item["text"]} for item in items if _is_draft(item)]
        if len(good) != len(items):
            with suppress(OSError):     # phần không đọc được vẫn còn một bản để cứu bằng tay
                shutil.copyfile(path, path.with_suffix(".hong.json"))
        return good

    def _lock(self, number: int) -> bool:
        handle = system.lock(self.folder / f"nhap-{number}.lock")
        if handle is None:
            return False
        self._locks[number] = handle
        return True

    def _unlock(self, number: int) -> None:
        system.unlock(self._locks.pop(number))


def _is_draft(item) -> bool:
    return isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("title", "text"))
