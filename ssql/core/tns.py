"""Đọc tnsnames.ora và dựng chuỗi kết nối."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .. import system


@dataclass(frozen=True)
class TnsEntry:
    alias: str
    descriptor: str     # (DESCRIPTION=...) đã gộp về một dòng
    host: str = ""
    port: int | None = None
    service_name: str = ""
    sid: str = ""

    @property
    def summary(self) -> str:
        target = self.service_name or self.sid
        return f"{self.host}:{self.port or ''}/{target}" if self.host else ""


def parse_tnsnames(content: str) -> list[TnsEntry]:
    """Phân tích nội dung tnsnames.ora. Mục hỏng bị bỏ qua, mục khác vẫn đọc được."""
    content = _strip_comments(content)
    entries: list[TnsEntry] = []
    pos = 0
    while (equal := content.find("=", pos)) >= 0:
        # Mục trước bị hỏng có thể để lại rác; tên luôn nằm ở dòng cuối trước dấu "=".
        lines = content[pos:equal].strip().splitlines()
        names = lines[-1] if lines else ""
        if len(lines) > 1 and lines[-2].rstrip().endswith(","):
            names = " ".join(lines[-2:])
        start = equal + 1
        while start < len(content) and content[start].isspace():
            start += 1
        if content[start : start + 1] != "(":
            # Ví dụ IFILE=/duong/dan: giá trị tới hết dòng.
            newline = content.find("\n", equal)
            pos = len(content) if newline < 0 else newline + 1
            continue
        end = _matching_paren(content, start)
        if end is None:
            newline = content.find("\n", equal)
            pos = len(content) if newline < 0 else newline + 1
            continue
        # Bỏ khoảng trắng, trừ trong ngoặc kép: tên trên chứng chỉ TCPS có thể có dấu cách.
        descriptor = re.sub(r'("[^"\n]*")|\s+', lambda match: match[1] or "", content[start:end])
        for alias in filter(None, (name.strip() for name in names.split(","))):
            if re.fullmatch(r"[\w.\-$#]+", alias):
                entries.append(_entry(alias, descriptor))
        pos = end
    return entries


def _strip_comments(content: str) -> str:
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"#[^\n]*", "", content)


def _matching_paren(content: str, start: int) -> int | None:
    depth = 0
    for index in range(start, len(content)):
        if content[index] == "(":
            depth += 1
        elif content[index] == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    return None


def _entry(alias: str, descriptor: str) -> TnsEntry:
    def value(key: str) -> str:
        match = re.search(rf"\({key}=([^()]*)\)", descriptor, re.I)
        return match[1].strip("\"'") if match else ""

    port = value("PORT")
    return TnsEntry(
        alias, descriptor, value("HOST"), int(port) if port.isdigit() else None,
        value("SERVICE_NAME"), value("SID"),
    )


def candidate_files(own: Path) -> list[Path]:
    """Những nơi tnsnames.ora thường nằm; ``own`` là thư mục riêng của ứng dụng, được xem trước."""
    folders = [own]
    if tns_admin := os.environ.get("TNS_ADMIN"):
        folders.append(Path(tns_admin))
    if oracle_home := os.environ.get("ORACLE_HOME"):
        folders.append(Path(oracle_home) / "network" / "admin")
    files = [folder / "tnsnames.ora" for folder in [*folders, *system.tns_folders()]]
    hidden = Path.home() / ".tnsnames.ora"
    return [path for path in [*files, hidden] if path.is_file()]


def read_file(path: str | os.PathLike) -> list[TnsEntry]:
    """Mọi tên trong file, kể cả ở các file nó gọi thêm bằng IFILE (kiểu Oracle EBS hay dùng)."""
    entries: dict[str, TnsEntry] = {}
    waiting, seen = [Path(path)], set()
    while waiting:
        file = waiting.pop(0)
        if (place := file.resolve()) in seen or seen and not file.is_file():
            continue        # file gọi thêm thường chỉ có trên máy chủ
        seen.add(place)
        raw = file.read_bytes()
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            content = raw.decode("cp1258", errors="replace")
        for entry in parse_tnsnames(content):
            entries.setdefault(entry.alias.upper(), entry)
        for name in re.findall(r"^\s*IFILE\s*=\s*(\S[^\n]*)", _strip_comments(content), re.I | re.M):
            waiting.append(file.parent / name.strip().strip("\"'"))
    return [entries[alias] for alias in sorted(entries)]


def with_network_options(descriptor: str, *, connect_timeout: int, keep_alive: int) -> str:
    """Thêm thời gian chờ (giây) và gói giữ kết nối (phút), trừ khi tnsnames.ora đã ghi sẵn.

    Phải ghi vào descriptor: ở chế độ thick driver chuyển nguyên chuỗi này cho Instant
    Client, còn các tham số tương ứng của oracledb.connect không có tác dụng.
    """
    options = {"TRANSPORT_CONNECT_TIMEOUT": connect_timeout, "EXPIRE_TIME": keep_alive}
    extra = "".join(
        f"({key}={value})" for key, value in options.items() if not re.search(rf"\({key}=", descriptor, re.I)
    )
    return re.sub(r"\(DESCRIPTION=", lambda match: match[0] + extra, descriptor, flags=re.I)


def build_descriptor(host: str, port: int, *, service: str = "", sid: str = "") -> str:
    """Dựng descriptor đầy đủ; dạng này chạy như nhau ở chế độ thin và thick."""
    if bool(service) == bool(sid):
        raise ValueError("Cần đúng một trong hai: service name hoặc SID")
    for value in (host, service, sid):
        if re.search(r"[()=\s]", value):
            raise ValueError(f"Giá trị không hợp lệ: {value}")
    if not host:
        raise ValueError("Chưa nhập máy chủ")
    target = f"(SERVICE_NAME={service})" if service else f"(SID={sid})"
    return (
        f"(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST={host})(PORT={int(port)}))"
        f"(CONNECT_DATA={target}))"
    )
