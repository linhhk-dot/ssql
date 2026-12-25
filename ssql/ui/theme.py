"""Màu sắc và phong cách chung, theo hệ thiết kế Redwood.

Các bậc màu lấy từ giao diện Redwood mà Oracle công bố trong Oracle JET: nền trung tính
ấm, thanh đầu màu vỏ cây, nút chính đậm, màu nhấn xanh nước (sáng) hoặc vàng (tối).
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QFontInfo, QPalette
from PyQt6.QtWidgets import QApplication, QWidget

from .. import system


@dataclass(frozen=True)
class Theme:
    name: str           # tên thư mục con trong assets
    page: str           # nền cửa sổ
    surface: str        # thẻ, ô soạn thảo, lưới, ô nhập
    raised: str         # menu, danh sách thả xuống
    text: str
    muted: str
    disabled: str
    border: str         # viền ô nhập, nút
    line: str           # đường chia mảnh
    hover: str          # lớp phủ, có độ trong nên chỉ dùng trong stylesheet
    active: str
    accent: str
    link: str
    selection: str      # chữ đang chọn
    selected: str       # dòng đang chọn
    cta: str            # nút chính
    cta_hover: str
    cta_text: str
    caret_line: str
    null_cell: str
    keyword: str
    builtin: str
    string: str
    number: str
    comment: str
    error: str
    warning: str
    success: str
    info: str
    error_soft: str
    warning_soft: str
    success_soft: str
    info_soft: str


LIGHT = Theme(
    name="light", page="#f5f4f2", surface="#ffffff", raised="#ffffff", text="#161513", muted="#5c5b59",
    disabled="#a2a1a0", border="#8a8a89", line="#e0deda", hover="rgba(22,21,19,8%)", active="rgba(22,21,19,16%)",
    accent="#0e7297", link="#00688c", selection="#b4d5e1", selected="#e4f1f7",
    cta="#312d2a", cta_hover="#47423e", cta_text="#ffffff", caret_line="#f5f4f2", null_cell="#f9f5ed",
    keyword="#00688c", builtin="#74478c", string="#a5421a", number="#436b1d", comment="#7b7570",
    error="#b3311f", warning="#8f520a", success="#436b1d", info="#00688c",
    error_soft="#fff1ef", warning_soft="#fdf2e5", success_soft="#ebf8de", info_soft="#edf6f9",
)
DARK = Theme(
    name="dark", page="#201e1c", surface="#161513", raised="#312d2a", text="#fbf9f8", muted="#bcb6b1",
    disabled="#6f6964", border="#8b8580", line="#3a3632", hover="rgba(255,255,255,8%)", active="rgba(255,255,255,14%)",
    accent="#f0cc71", link="#f0cc71", selection="#5a4d2c", selected="#3d3524",
    cta="#fbf9f8", cta_hover="#e4e1dd", cta_text="#161513", caret_line="#201e1c", null_cell="#211e18",
    keyword="#8fbfd0", builtin="#cdb0de", string="#eba57f", number="#a9d383", comment="#9e9892",
    error="#ff8675", warning="#f0a957", success="#8ac94f", info="#8fbfd0",
    error_soft="#45170f", warning_soft="#452705", success_soft="#1f330e", info_soft="#053242",
)
HEADER = "#312d2a"
_ON_HEADER = {"on_header": "#ffffff", "lost": "#ff8675"}     # thanh đầu tối ở cả hai giao diện
APPEARANCES = {"light": "Sáng", "dark": "Tối", "system": "Theo hệ thống"}
_SCHEMES = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark, "system": Qt.ColorScheme.Unknown}

# Màu nhận diện loại đối tượng: (giao diện sáng, giao diện tối)
_KINDS = {
    "TABLE": ("#245d63", "#7fb8bd"), "VIEW": ("#437c94", "#8fbfd0"), "MATERIALIZED VIEW": ("#437c94", "#8fbfd0"),
    "PACKAGE": ("#9b5734", "#dd9f79"), "PACKAGE BODY": ("#9b5734", "#dd9f79"),
    "PROCEDURE": ("#4c825c", "#8fc49e"), "FUNCTION": ("#846a92", "#c3a9d1"), "TRIGGER": ("#b9660b", "#f0a957"),
    "TYPE": ("#925865", "#d69fab"), "TYPE BODY": ("#925865", "#d69fab"), "SEQUENCE": ("#6b7494", "#adb6d6"),
    "SYNONYM": ("#4f7d7b", "#96c5c2"), "INDEX": ("#8a7400", "#d6bf4f"), "DATABASE LINK": ("#4a6fa5", "#a3bce3"),
    "QUEUE": ("#5f7a2d", "#b3cc80"), "JOB": ("#a04a78", "#e0a3c3"),
    "JAVA SOURCE": ("#8b5e3c", "#d3ab8b"), "JAVA CLASS": ("#8b5e3c", "#d3ab8b"), "JAVA RESOURCE": ("#8b5e3c", "#d3ab8b"),
}
# Màu các đường trong biểu đồ: (sáng, tối). Đã đo để người mù màu vẫn phân biệt được khi xếp cạnh nhau
# theo đúng thứ tự này; đổi màu hay đổi thứ tự thì phải đo lại.
_CHART = {
    "chart_green": ("#2f7434", "#3e8343"), "chart_blue": ("#339bc9", "#42a7d6"), "chart_ochre": ("#c17f2c", "#ce8b3a"),
    "chart_purple": ("#6f4fa1", "#8d6cc2"), "chart_red": ("#af2b25", "#d24d42"), "chart_other": ("#a39e99", "#77716c"),
}
# Huy hiệu môi trường: (nền, chữ), giống nhau ở cả hai giao diện để PROD luôn dễ nhận ra
BADGES = {
    "DEV": ("#8ac94f", "#161513"), "UAT": ("#f0a957", "#161513"), "PROD": ("#d63b25", "#ffffff"),
    "pending": ("#f0cc71", "#161513"),
}
AVATARS = ("#9b5734", "#4f7d7b", "#4c825c", "#925865", "#437c94", "#6b7494", "#846a92", "#6f757e")


class _Notifier(QObject):
    changed = pyqtSignal()      # đổi sáng/tối khi ứng dụng đang chạy


notifier = _Notifier()
_ASSETS = Path(__file__).parent / "assets"
_current = LIGHT
_appearance = "light"


def current() -> Theme:
    return _current


def color(tone: str) -> str:
    """Mã màu của một vai trò ("text", "error"...) hoặc một loại đối tượng ("TABLE"...)."""
    for pairs in (_KINDS, _CHART):
        if tone in pairs:
            return pairs[tone][_current is DARK]
    return _ON_HEADER.get(tone) or getattr(_current, tone)


def set_tone(widget: QWidget, tone: str) -> None:
    """Màu chữ theo vai trò; đặt bằng thuộc tính nên tự đổi khi đổi sáng/tối."""
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def start(arguments: list[str]) -> QApplication:
    """Tạo QApplication với font có đủ chữ tiếng Việt và cỡ chữ như nhau trên mọi máy."""
    if system.WINDOWS:
        app = QApplication(arguments)
        scale = 7 / 6       # Windows để chữ 9 pt, nhỏ hơn GNOME (11 pt) và cỡ chữ gốc của Redwood (14 px, tức 10,5 pt)
    else:
        os.environ["FONTCONFIG_FILE"] = str(_ASSETS / "fonts.conf")
        app = QApplication(arguments)
        QFontDatabase.families()        # nạp font ngay, để bỏ được biến môi trường ở dòng dưới
        del os.environ["FONTCONFIG_FILE"]       # chương trình mở từ ứng dụng này vẫn dùng font như thường
        # Noto Sans thay cho Ubuntu Sans thì rộng hơn ở cùng cỡ.
        scale = 1 if QFontInfo(app.font()).family() == app.font().family() else 21 / 22
    app.setStyle("Fusion")
    font = app.font()
    if scale != 1 and font.pointSizeF() > 0:
        font.setPointSizeF(round(font.pointSizeF() * scale, 1))
        app.setFont(font)
    return app


_MONOSPACE = ("JetBrains Mono", "Cascadia Mono", "Consolas") if system.WINDOWS else (
    "JetBrains Mono", "Noto Sans Mono", "Liberation Mono", "DejaVu Sans Mono")


def monospace(size: int) -> QFont:
    families = set(QFontDatabase.families())
    for family in _MONOSPACE:
        if family in families:
            break
    font = QFont(family, size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def follow_system(app: QApplication) -> None:
    """Đổi theo hệ thống ngay khi người dùng gạt sáng/tối trong cài đặt của máy."""
    app.styleHints().colorSchemeChanged.connect(lambda _: _appearance == "system" and apply(app, "system"))


def apply(app: QApplication, appearance: str = "light") -> None:
    global _current, _appearance
    _appearance = appearance if appearance in APPEARANCES else "light"
    if system.WINDOWS:      # để thanh tiêu đề do Windows vẽ cũng sáng tối theo
        app.styleHints().setColorScheme(_SCHEMES[_appearance])
    if _appearance == "system":
        dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    else:
        dark = _appearance == "dark"
    _current = theme = DARK if dark else LIGHT
    palette = QPalette()
    role = QPalette.ColorRole
    for item, value in {
        role.Window: theme.page, role.WindowText: theme.text, role.Base: theme.surface,
        role.AlternateBase: theme.caret_line, role.Text: theme.text, role.Button: theme.surface,
        role.ButtonText: theme.text, role.ToolTipBase: HEADER, role.ToolTipText: "#ffffff",
        role.Highlight: theme.selection, role.HighlightedText: theme.text, role.Link: theme.link,
        role.PlaceholderText: theme.muted, role.Mid: theme.line, role.Dark: theme.line,
        role.Light: theme.surface, role.Accent: theme.accent,
    }.items():
        palette.setColor(item, QColor(value))
    for item in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, item, QColor(theme.disabled))
    app.setPalette(palette)
    size = app.font().pointSizeF() if app.font().pointSizeF() > 0 else 11.0
    assets = (_ASSETS / theme.name).as_posix()
    app.setStyleSheet(_STYLE.format(
        assets=assets, header=HEADER, small=size - 1.5, tiny=size - 2, title=size + 1.5, heading=size + 7,
        **asdict(theme),
    ))
    app.setFont(app.font())     # lần đầu gọi setStyleSheet, Qt nạp font riêng của từng loại widget từ GNOME
    notifier.changed.emit()


_STYLE = """
QWidget {{ color: {text}; }}
QMainWindow, QDialog, QMessageBox {{ background: {page}; }}
QMainWindow::separator {{ background: {page}; width: 8px; height: 8px; }}

*[tone="muted"] {{ color: {muted}; }}
*[tone="error"] {{ color: {error}; }}
*[tone="warning"] {{ color: {warning}; }}
*[tone="success"] {{ color: {success}; }}
*[tone="info"] {{ color: {info}; }}
QLabel[kind="small"] {{ font-size: {small}pt; }}
QLabel[kind="title"] {{ font-size: {title}pt; font-weight: 700; }}
QLabel[kind="heading"] {{ font-size: {heading}pt; font-weight: 800; }}

/* Thanh đầu */
#header {{ background: {header}; }}
#header QLabel, #header QToolButton {{ color: #ffffff; }}
#header #brand {{ font-size: {title}pt; font-weight: 800; padding-right: 10px; }}
#header QMenuBar {{ background: transparent; color: #ffffff; }}
#header QMenuBar::item {{ background: transparent; color: #ffffff; padding: 6px 10px; border-radius: 4px; }}
#header QMenuBar::item:selected, #header QMenuBar::item:pressed {{ background: rgba(255,255,255,16%); }}
#header QToolButton {{ padding: 5px 8px; }}
#header QToolButton:hover {{ background: rgba(255,255,255,12%); }}
#header QToolButton:focus {{ border-color: rgba(255,255,255,60%); }}

QMenu {{ background: {raised}; border: 1px solid {line}; padding: 6px 0; }}
QMenu::item {{ padding: 7px 30px 7px 16px; }}
QMenu::item:selected {{ background: {active}; }}
QMenu::item:disabled {{ color: {disabled}; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 6px 0; }}
QMenu::icon {{ padding-left: 14px; }}

/* Thẻ và ô nhập */
QFrame[card="true"] {{ background: {surface}; border: 1px solid {line}; border-radius: 6px; }}
QFrame[field="true"] {{ background: {surface}; border: 1px solid {border}; border-radius: 4px; }}
QFrame[field="true"][active="true"] {{ border: 2px solid {accent}; }}
QFrame[field="true"]:disabled {{ border-color: {line}; }}
QFrame[field="true"] > QLabel {{ color: {muted}; font-size: {tiny}pt; background: transparent; }}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {{ background: {surface}; border: 1px solid {border};
    border-radius: 4px; padding: 5px 8px; selection-background-color: {selection}; selection-color: {text}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 2px solid {accent}; padding: 4px 7px; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {disabled}; border-color: {line}; }}
*[bare="true"], *[bare="true"]:focus {{ border: 0; border-radius: 0; padding: 0; background: transparent; }}
QComboBox[bare="true"], QComboBox[bare="true"]:focus {{ padding-left: 2px; }}
QComboBox[bare="true"]:editable {{ padding-left: 0; }}
QComboBox::drop-down {{ border: 0; width: 24px; }}
QComboBox::down-arrow {{ image: url("{assets}/down.svg"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {raised}; border: 1px solid {line}; padding: 4px 0; outline: 0;
    selection-background-color: {active}; selection-color: {text}; }}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 10px; }}
QTableView QComboBox {{ border: 0; border-radius: 0; padding: 0 6px; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; background: {surface}; border: 1px solid {border}; border-radius: 2px; }}
QCheckBox::indicator:hover {{ border-color: {text}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; image: url("{assets}/check.svg"); }}
QCheckBox:focus {{ color: {link}; }}

#browserTitle {{ background: {surface}; border: 1px solid {line}; border-bottom: 0;
    border-top-left-radius: 6px; border-top-right-radius: 6px; }}
#browserBody {{ background: {surface}; border: 1px solid {line}; border-top: 0;
    border-bottom-left-radius: 6px; border-bottom-right-radius: 6px; }}
#side {{ background: {surface}; }}
#plain {{ background: transparent; }}
#nav {{ background: transparent; }}
#nav::item {{ padding: 0 6px; border-radius: 4px; }}
#nav::item:selected {{ font-weight: 600; }}
QFrame[button="true"]:hover {{ border-color: {border}; background: {caret_line}; }}
QFrame[button="true"]:focus {{ border: 2px solid {accent}; }}

/* Nút: chính (đậm), viền, và không viền */
QPushButton {{ background: transparent; border: 1px solid {border}; border-radius: 4px; padding: 7px 16px; font-weight: 600; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:pressed {{ background: {active}; }}
QPushButton:focus {{ border: 2px solid {accent}; padding: 6px 15px; }}
QPushButton:disabled {{ color: {disabled}; border-color: {line}; }}
QPushButton:default {{ background: {cta}; border-color: {cta}; color: {cta_text}; }}
QPushButton:default:hover, QPushButton:default:pressed {{ background: {cta_hover}; }}
QPushButton:default:focus {{ border: 2px solid {accent}; }}
QPushButton:default:disabled {{ background: {hover}; border-color: transparent; color: {disabled}; }}
QPushButton[flat="true"] {{ border-color: transparent; padding: 7px 10px; }}
#corner QPushButton {{ padding: 3px 12px; }}
#corner QPushButton:focus {{ padding: 2px 11px; }}
QPushButton[segment="left"] {{ border-top-right-radius: 0; border-bottom-right-radius: 0; font-weight: 400; }}
QPushButton[segment="right"] {{ border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: 0; font-weight: 400; }}
QPushButton[segment]:checked {{ background: {active}; }}
QPushButton[segment]:focus {{ border: 1px solid {accent}; padding: 7px 16px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 5px 8px; }}
QToolButton:hover {{ background: {hover}; }}
QToolButton:pressed, QToolButton:checked {{ background: {active}; }}
QToolButton:focus {{ border-color: {accent}; }}
QToolButton:disabled {{ color: {disabled}; }}

QToolBar {{ background: {page}; border: 0; padding: 7px 8px 6px 8px; spacing: 3px; }}
QToolBar::separator {{ background: {line}; width: 1px; margin: 5px 7px; }}
QToolBar QToolButton {{ padding: 6px 8px; font-weight: 600; }}
QToolBar #primary {{ background: {cta}; color: {cta_text}; padding: 6px 16px 6px 12px; }}
QToolBar #primary:hover, QToolBar #primary:pressed {{ background: {cta_hover}; }}
QToolBar #primary:disabled {{ background: {hover}; color: {disabled}; }}
QToolBar #outlined {{ border-color: {border}; padding: 6px 12px 6px 9px; margin-right: 4px; }}
QToolBar #outlined:disabled {{ border-color: {line}; }}

/* Tab: gạch chân đậm dưới tab đang mở */
QTabWidget::pane {{ border: 0; }}
QTabBar {{ qproperty-drawBase: 0; background: transparent; }}
QTabBar::tab {{ background: transparent; color: {muted}; padding: 8px 12px 6px 12px; margin-right: 4px;
    border: 0; border-bottom: 3px solid transparent; font-weight: 600; }}
QTabBar::tab:hover {{ color: {text}; border-bottom-color: {line}; }}
QTabBar::tab:selected {{ color: {text}; border-bottom-color: {text}; }}
QTabBar::tab:focus {{ border-bottom-color: {accent}; }}
QTabBar::tab:bottom {{ border-bottom: 0; border-top: 3px solid transparent; padding: 6px 12px 7px 12px; }}
QTabBar::tab:bottom:selected {{ border-top-color: {text}; }}
QTabBar::close-button {{ image: url("{assets}/close.svg"); subcontrol-position: right; }}
QTabBar::close-button:hover {{ image: url("{assets}/close-hover.svg"); }}
QTabBar::scroller {{ width: 52px; }}
QTabBar::tear {{ width: 0; }}
QTabBar QToolButton {{ border: 0; border-radius: 4px; padding: 0; }}
QTabBar QToolButton:hover {{ background: {hover}; }}
QTabBar QToolButton::left-arrow, QTabBar QToolButton::right-arrow {{ width: 16px; height: 16px; }}
QTabBar QToolButton::left-arrow {{ image: url("{assets}/left.svg"); }}
QTabBar QToolButton::right-arrow {{ image: url("{assets}/closed.svg"); }}
QTabBar QToolButton::left-arrow:disabled {{ image: url("{assets}/left-off.svg"); }}
QTabBar QToolButton::right-arrow:disabled {{ image: url("{assets}/right-off.svg"); }}

/* Bảng, cây, danh sách */
QTableView, QTreeView, QListView {{ background: {surface}; border: 0; gridline-color: {line}; outline: 0;
    selection-background-color: {selected}; selection-color: {text}; }}
QTreeView::item, QListView::item {{ padding: 3px 0; border: 0; }}
QTreeView::item:hover, QListView::item:hover {{ background: {hover}; }}
QTreeView::item:selected, QListView::item:selected {{ background: {selected}; color: {text}; }}
QTreeView::item:disabled {{ color: {muted}; background: transparent; }}
QTreeView::branch {{ background: transparent; }}
QTreeView::branch:has-children:closed {{ image: url("{assets}/closed.svg"); }}
QTreeView::branch:has-children:open {{ image: url("{assets}/open.svg"); }}
#data::item {{ padding: 0 5px; }}
#data::item:selected {{ background: {selected}; }}
QHeaderView {{ background: {surface}; border: 0; }}
QHeaderView::section {{ background: {surface}; color: {text}; border: 0; border-right: 1px solid {line};
    border-bottom: 1px solid {border}; padding: 5px 7px; font-weight: 600; }}
QHeaderView::section:vertical {{ color: {muted}; font-weight: 400; border-bottom-color: {line}; }}
QHeaderView::up-arrow {{ image: url("{assets}/up.svg"); }}
QHeaderView::down-arrow {{ image: url("{assets}/down.svg"); }}
QHeaderView::down-arrow, QHeaderView::up-arrow {{ subcontrol-origin: margin; subcontrol-position: top center; width: 11px; height: 11px; }}
QTableCornerButton::section {{ background: {surface}; border: 0; border-right: 1px solid {line}; border-bottom: 1px solid {border}; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 8px; }}
QSplitter::handle:vertical {{ height: 8px; }}
QDockWidget {{ border: 0; }}
QStatusBar {{ background: {page}; color: {muted}; border-top: 1px solid {line}; }}
QStatusBar::item {{ border: 0; }}
QToolTip {{ background: {header}; color: #ffffff; border: 1px solid {header}; padding: 5px 8px; }}
#qt_msgbox_label {{ font-weight: 600; }}
#qt_msgbox_informativelabel {{ color: {muted}; }}
#popup {{ background: {raised}; border: 1px solid {border}; border-radius: 0; }}
#log {{ background: transparent; border: 0; border-radius: 0; padding: 4px 10px; }}

QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle {{ background: {line}; border-radius: 3px; margin: 2px; min-height: 28px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: {border}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: transparent; border: 0; }}
"""
