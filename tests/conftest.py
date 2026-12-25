import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def app():
    from PyQt6.QtWidgets import QApplication

    from ssql.ui import theme

    application = QApplication.instance() or theme.start([])
    theme.apply(application)
    return application


@pytest.fixture(autouse=True)
def private_folders(tmp_path, monkeypatch):
    """Test không được đụng tới cấu hình thật của người dùng."""
    for config, data in (("XDG_CONFIG_HOME", "XDG_DATA_HOME"), ("APPDATA", "LOCALAPPDATA")):
        monkeypatch.setenv(config, str(tmp_path / "config"))
        monkeypatch.setenv(data, str(tmp_path / "data"))


@pytest.fixture(autouse=True)
def errors_in_handlers(monkeypatch):
    """Hàm xử lý sự kiện ném lỗi thì PyQt dừng cả tiến trình, không ai biết vì sao. Ở đây chỉ test đó hỏng, kèm chỗ sai."""
    caught = []
    monkeypatch.setattr("sys.excepthook", lambda kind, error, trace: caught.append(error))
    yield
    if caught:
        raise caught[0]


def client_folder(folder, machine=0x8664):
    """Thư mục mà ứng dụng nhận là Instant Client trên hệ đang chạy; ``machine`` là loại máy ghi trong file DLL của Windows."""
    from ssql import system

    folder.mkdir(parents=True, exist_ok=True)
    head = bytearray(b"MZ" + bytes(0x100))
    head[0x3C:0x40] = (0x80).to_bytes(4, "little")
    head[0x80:0x86] = b"PE\0\0" + machine.to_bytes(2, "little")
    (folder / system.client_library()).write_bytes(head)
    return str(folder)


def discard(widget):
    """Xóa hẳn một cửa sổ. Test không chạy exec() nên deleteLater() phải được gọi tới cùng bằng tay."""
    from PyQt6.QtCore import QCoreApplication, QEvent

    QCoreApplication.processEvents()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def squeezed(root):
    """Các nút đang bị ép nhỏ hơn chữ của chúng."""
    from PyQt6.QtWidgets import QPushButton

    return [(button.text(), button.height(), button.sizeHint().height()) for button in root.findChildren(QPushButton)
            if button.isVisible() and (button.height() < button.sizeHint().height() or button.width() < button.sizeHint().width())]


def cut_cells(root):
    """Các ô không hiện đủ chữ dù cột vẫn còn được phép rộng thêm, trong mọi bảng số liệu của ``root``."""
    from ssql.ui.table import DataTable

    found = []
    for table in [root] if isinstance(root, DataTable) else root.findChildren(DataTable):
        for column, about in enumerate(table.model_.columns):
            width = table.columnWidth(column)
            for number in range(table.proxy.rowCount() if width < (640 if about.kind == "path" else 320) else 0):
                index = table.proxy.index(number, column)
                if index.data() and table.sizeHintForIndex(index).width() > width:
                    found.append((about.title, index.data()))
    return found


@pytest.fixture(params=[0, 3], ids=["windows", "gnome"])
def button_order(app, request):
    """GNOME để Hủy lên trước nút đồng ý. Phải đặt cho cả ứng dụng, vì Qt nhớ thứ tự ngay lúc tạo nút."""
    before = app.styleSheet()
    app.setStyleSheet(f"{before}\nQDialogButtonBox {{ button-layout: {request.param}; }}")
    yield request.param
    app.setStyleSheet(before)


@pytest.fixture
def wait(app):
    def until(condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError("Chờ quá lâu")
            app.processEvents()
            time.sleep(0.002)

    return until


@pytest.fixture
def database():
    from fake import FakeDatabase

    fake = FakeDatabase()
    yield fake
    assert fake.misuse == []    # driver thật sẽ từ chối những lần gọi này


@pytest.fixture
def window(app, wait, database):
    from ssql.config import Profile, Settings
    from ssql.ui.main import MainWindow
    from ssql.ui.workspace import Workspace

    workspace = Workspace(Settings(), database)
    main = MainWindow(workspace)
    main._connection_changed()
    main.show()
    profile = Profile(name="EBS UAT", user="apps", host="uat.local", target="UAT", use_sid=True, environment="UAT")
    workspace.connect(profile, "x", lambda: None, lambda error: pytest.fail(str(error)))
    wait(lambda: workspace.is_connected)
    wait(lambda: not workspace.util.busy)
    yield main
    if database.gate:
        database.gate.set()
    if workspace.is_connected:      # việc còn dở mà bị ngắt thì hiện hộp thoại báo lỗi, không có ai bấm đóng
        wait(lambda: not workspace.main.busy and not workspace.util.busy)
    workspace.disconnect()
    main._draft_timer.stop()
    main._drafts.close()
    discard(main)
