"""Đưa lỗi biên dịch và lỗi chạy PL/SQL về đúng dòng trong trình soạn thảo."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Callable

from .lexer import code_tokens, line_col, offset_of
from .splitter import Statement, UnitHeader, parse_unit


@dataclass(frozen=True)
class CompileError:
    line: int           # dòng trong trình soạn thảo, đếm từ 0
    column: int         # cột, đếm từ 0
    message: str
    is_warning: bool = False


def map_compile_errors(statement: str, start_line: int, start_col: int, rows) -> list[CompileError]:
    """Đổi các dòng của ALL_ERRORS sang vị trí trong trình soạn thảo.

    ``rows`` là các bộ (line, position, text, attribute). Oracle đếm dòng từ
    từ khóa loại đối tượng (PACKAGE, PROCEDURE...), không phải từ CREATE.
    Riêng trigger, dòng được đếm từ DECLARE/BEGIN.
    """
    header = parse_unit(statement)
    base = _base_offset(header)
    base_line, base_col = line_col(statement, base)
    if base_line == 0:
        base_col += start_col
    errors = []
    for line, position, message, attribute in rows:
        line, position = int(line or 0), int(position or 0)
        column = max(0, position - 1) + (base_col if line <= 1 else 0)
        errors.append(
            CompileError(
                start_line + base_line + max(0, line - 1), column,
                (message or "").strip(), (attribute or "ERROR").upper() == "WARNING",
            )
        )
    return drop_noise(errors)


def _base_offset(header: UnitHeader | None) -> int:
    if header is None:
        return 0
    if header.type == "TRIGGER" and header.body_offset is not None:
        return header.body_offset
    return header.type_offset


def on_screen(items: list[CompileError], statement: Statement, locate: Callable[[int], tuple[int, int]]) -> list[CompileError]:
    """Đổi vị trí tính trong câu gửi cho Oracle ra vị trí trên màn hình.

    Hai nơi lệch nhau khi câu có biến thay thế, hoặc là lệnh EXEC đã được viết lại thành khối.
    ``locate`` đổi một vị trí của đoạn đang chạy ra (dòng, cột) trong ô soạn thảo.
    """
    placed = []
    for item in items:
        inside = statement.shift + offset_of(statement.text, item.line, item.column)
        line, column = locate(statement.start + max(0, inside))
        placed.append(replace(item, line=line, column=column))
    return placed


def drop_noise(errors: list[CompileError]) -> list[CompileError]:
    """Bỏ 'Statement ignored' vì nó chỉ lặp lại lỗi thật ngay cạnh."""
    useful = [e for e in errors if not re.search(r"PL/SQL: .*\bignored\s*$", e.message)]
    return useful or errors


_BLOCK_POSITION = re.compile(r"ORA-06550: line (\d+), column (\d+):\s*\n?(.*?)(?=\nORA-|\Z)", re.S)
_ANONYMOUS_LINE = re.compile(r"ORA-06512: at line (\d+)")


def block_errors(message: str, start_line: int) -> list[CompileError]:
    """Lỗi của một khối vô danh, lấy từ thông báo ORA-06550 / ORA-06512."""
    errors = [
        CompileError(start_line + int(line) - 1, max(0, int(column) - 1), detail.strip())
        for line, column, detail in _BLOCK_POSITION.findall(message)
    ]
    if errors:
        return drop_noise(errors)
    # Dòng cuối cùng trong ngăn xếp là lời gọi nằm trong khối của người dùng.
    if lines := _ANONYMOUS_LINE.findall(message):
        first = message.strip().splitlines()[0]
        return [CompileError(start_line + int(lines[-1]) - 1, 0, first)]
    return []


def char_offset(statement: str, offset: int) -> int:
    """Đổi vị trí lỗi Oracle trả về (đếm theo byte) sang vị trí ký tự.

    Database không dùng UTF-8 thì mỗi ký tự là một byte. Khi đó số gốc rơi đúng đầu
    một từ, còn số quy đổi thường rơi vào giữa từ, nhờ vậy phân biệt được.
    """
    by_byte = len(statement.encode()[:offset].decode(errors="ignore"))
    if by_byte == offset:
        return offset
    starts = {token.start for token in code_tokens(statement)}
    return offset if offset in starts and by_byte not in starts else by_byte


_HINTS = {
    "DPY-3010": "Database cũ hơn 12.1 nên cần Oracle Instant Client 19.",
    "DPY-3015": "Mật khẩu của user này lưu kiểu cũ (10G), cần Oracle Instant Client 19.",
    "DPY-3001": "Máy chủ bắt buộc mã hóa đường truyền, cần Oracle Instant Client 19.",
    "DPY-6005": "Không tới được máy chủ. Kiểm tra VPN hoặc mạng công ty, rồi tới host và port.",
    "DPY-6000": "Listener từ chối kết nối. Kiểm tra service name / SID.",
    "DPY-6001": "Máy chủ không có service name này. Thử lại bằng SID.",
    "DPY-6003": "Máy chủ không có SID này. Thử lại bằng service name.",
    "DPI-1047": "Không nạp được Oracle Instant Client. Mở lại ứng dụng, nếu vẫn lỗi thì chọn lại thư mục.",
    "ORA-01017": "Sai user hoặc mật khẩu.",
    "ORA-12154": "Không tìm thấy tên TNS.",
    "ORA-12170": "Không tới được máy chủ. Kiểm tra VPN hoặc mạng công ty.",
    "ORA-12535": "Không tới được máy chủ. Kiểm tra VPN hoặc mạng công ty.",
    "ORA-12543": "Không tới được máy chủ. Kiểm tra VPN hoặc mạng công ty.",
    "ORA-12545": "Không tìm thấy máy chủ này. Kiểm tra lại host, hoặc VPN / mạng công ty.",
    "ORA-12541": "Máy chủ có phản hồi nhưng không có listener ở port này.",
    "ORA-12514": "Máy chủ không có service name này. Thử lại bằng SID.",
    "ORA-12505": "Máy chủ không có SID này. Thử lại bằng service name.",
    "ORA-28000": "Tài khoản đang bị khóa.",
    "ORA-28001": "Mật khẩu đã hết hạn.",
    "ORA-01013": "Đã dừng theo yêu cầu.",
    "ORA-00942": "Không có bảng hoặc view này, hoặc user chưa được cấp quyền xem.",
    "ORA-01031": "User này không có quyền làm việc đó.",
    "ORA-00054": "Đối tượng đang bị phiên khác khóa. Xem ở Giám sát > Khóa.",
    "ORA-01652": "Temp tablespace hết chỗ. Xem phiên đang chiếm ở Giám sát > Undo và Temp.",
    "ORA-01653": "Tablespace đã đầy. Thêm datafile ở Giám sát > Tablespace.",
    "ORA-01654": "Tablespace đã đầy. Thêm datafile ở Giám sát > Tablespace.",
    "ORA-01119": "Máy chủ không tạo được file. Kiểm tra thư mục có tồn tại và Oracle ghi được vào đó không.",
    "ORA-01537": "Database đang dùng một file tên này rồi. Hãy đặt tên khác.",
    "ORA-01144": "Cỡ file vượt giới hạn của một file trong tablespace này.",
    "ORA-03206": "Cỡ tối đa vượt giới hạn của một file trong tablespace này.",
    "ORA-03297": "Phía sau mốc này còn dữ liệu nên không thu nhỏ được. Hãy chọn cỡ lớn hơn.",
    "ORA-00059": "Database đã tới giới hạn số file (tham số db_files), DBA phải nâng tham số rồi khởi động lại.",
    "ORA-32771": "Tablespace kiểu bigfile chỉ có một file. Hãy tăng cỡ file đang có.",
    "ORA-00030": "Phiên này đã kết thúc trước đó.",
    "ORA-00031": "Phiên đang hoàn tác dở, Oracle đánh dấu và sẽ ngắt ngay khi xong.",
    "ORA-31603": "Oracle không cho user này lấy DDL của đối tượng đó. Đối tượng của schema khác thì cần quyền SELECT_CATALOG_ROLE.",
}


NOT_ALLOWED = {"ORA-00942", "ORA-01031"}      # user chưa có quyền xem


def error_code(message: str) -> str:
    match = re.search(r"\b(?:ORA|DPY|DPI|PLS|TNS)-\d{4,5}\b", message)
    return match[0] if match else ""


def hint_for(message: str) -> str:
    for code in re.findall(r"\b(?:ORA|DPY|DPI)-\d{4,5}\b", message):
        if code in _HINTS:
            return _HINTS[code]
    return ""


CONNECTION_LOST = {
    "DPY-1001", "DPY-4011", "DPI-1080", "ORA-03113", "ORA-03114", "ORA-03135",
    "ORA-00028", "ORA-01012", "ORA-02396",
}


def is_connection_lost(message: str) -> bool:
    return error_code(message) in CONNECTION_LOST
