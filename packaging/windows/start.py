"""Điểm vào của sSQL.exe.

``sSQL.exe --check THƯ_MỤC`` dành cho máy đóng gói: nạp những phần mà bản đóng gói dễ thiếu, chụp cửa sổ chính,
ghi kết quả vào thư mục đó. Không cần database, không đụng tới cấu hình đang có.
"""

import os
import sys
import time
import traceback
from pathlib import Path


def driver() -> str:
    """Phần biên dịch sẵn của driver tự gọi nhiều module; thử nối tới một cổng không có ai nghe là nạp đủ cả."""
    import oracledb

    try:
        oracledb.connect(user="x", password="x", dsn="127.0.0.1:1/x")
    except oracledb.OperationalError as error:
        assert "DPY-6005" in str(error), error
    return oracledb.__version__


def passwords() -> str:
    from ssql import system

    store = system.password_store()
    assert store.get_password("ssql-check", "khong-co") is None
    return type(store.get_keyring()).__name__


def excel(folder: Path) -> str:
    import openpyxl

    path = folder / "thu.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["Đơn hàng", 1.5])
    book.save(path)
    assert [cell.value for cell in openpyxl.load_workbook(path).active[1]] == ["Đơn hàng", 1.5]
    return "ghi và đọc lại được"


def windows(folder: Path) -> str:
    from PyQt6.QtGui import QFontInfo

    from ssql.config import Settings
    from ssql.ui import icons, theme
    from ssql.ui.login import LoginDialog
    from ssql.ui.main import MainWindow
    from ssql.ui.workspace import Workspace

    app = theme.start([])
    theme.apply(app)
    app.setWindowIcon(icons.app_icon())
    window = MainWindow(Workspace(Settings()))
    window.resize(1200, 760)
    window.show()
    window.new_sql("-- Đơn hàng đã book trong tháng\nselect h.order_number, to_char(h.ordered_date, 'DD/MM') ngay\n  from oe_order_headers_all h;\n")
    dialog = LoginDialog(window.workspace, window, lambda: True)
    dialog.show()
    end = time.monotonic() + 1.5
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    for name, widget in (("cua-so", window), ("dang-nhap", dialog)):
        picture = widget.grab()
        assert picture.save(str(folder / f"{name}.png")), "không ghi được ảnh"
        image = picture.toImage()
        colors = {image.pixel(x, y) for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)}
        assert len(colors) > 40, f"{name} chỉ có {len(colors)} màu"     # thiếu bộ đọc SVG hoặc thiếu font thì gần như trắng trơn
    fonts = ", ".join(f"{QFontInfo(font).family()} {font.pointSizeF():g}" for font in (app.font(), theme.monospace(11)))
    dialog.close()
    window.close()
    return f"{app.platformName()}, chữ {fonts}"


def check(folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        os.environ[name] = str(folder / "rieng")
    from ssql import APP_NAME, __version__

    lines, broken = [f"{APP_NAME} {__version__}, Python {sys.version.split()[0]}"], 0
    for name, work in (("driver Oracle", driver), ("khóa hệ thống", passwords), ("Excel", lambda: excel(folder)), ("giao diện", lambda: windows(folder))):
        try:
            lines.append(f"ok    {name}: {work()}")
        except BaseException:
            broken += 1
            lines.append(f"HỎNG  {name}\n{traceback.format_exc()}")
        (folder / "ket-qua.txt").write_text("\n".join(lines) + "\n", "utf-8")      # sập giữa chừng thì vẫn biết tới đâu
    return broken


if __name__ == "__main__":
    if sys.argv[1:2] == ["--check"]:
        sys.exit(check(Path(sys.argv[2]).resolve()))
    from ssql.__main__ import main

    sys.exit(main())
