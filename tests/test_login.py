import json

import pytest

from conftest import client_folder, discard
from ssql import config
from ssql.db.backend import DbError
from ssql.ui.login import LoginDialog
from ssql.ui.workspace import Workspace, make_spec


@pytest.fixture
def passwords(monkeypatch):
    store = {}
    monkeypatch.setattr(config.PasswordStore, "get", staticmethod(lambda p: store.get(p.id, "")))
    monkeypatch.setattr(config.PasswordStore, "set", staticmethod(lambda p, value: store.update({p.id: value})))
    monkeypatch.setattr(config.PasswordStore, "delete", staticmethod(lambda p: store.pop(p.id, None)))
    return store


@pytest.fixture
def dialog(app, database, passwords):
    workspace = Workspace(config.Settings(), database)
    dialog = LoginDialog(workspace)
    dialog.name.setText("UAT")
    dialog.user.setText("apps")
    dialog.password.setText("bi_mat_123")
    dialog.host.setText("uat.local")
    dialog.target.setText("UAT")
    dialog.show()
    yield dialog
    workspace.disconnect()
    discard(dialog)


def saved_file():
    return (config.config_dir() / "config.json").read_text("utf-8")


def test_password_only_kept_when_asked(dialog, wait, passwords):
    dialog._connect()
    wait(lambda: dialog.workspace.is_connected)
    assert passwords == {} and "bi_mat_123" not in saved_file()


def test_password_goes_to_keyring_not_file(dialog, passwords):
    dialog.save_password.setChecked(True)
    dialog._save()
    assert list(passwords.values()) == ["bi_mat_123"] and "bi_mat_123" not in saved_file()
    dialog.save_password.setChecked(False)
    dialog._save()
    assert passwords == {}


def test_failure_shows_hint(dialog, wait, database):
    database.fail_connect = DbError("DPY-6005: cannot connect to database")
    dialog._connect()
    wait(lambda: not dialog._working)
    assert "VPN" in dialog.banner.text() and not dialog.workspace.is_connected


def test_settings_roundtrip_and_broken_file():
    settings = config.Settings(page_size=77, profiles=[config.Profile(name="A", user="apps")])
    config.save(settings)
    assert config.load() == settings
    raw = json.loads(saved_file())
    raw["tuong_lai"] = 1
    (config.config_dir() / "config.json").write_text(json.dumps(raw), "utf-8")
    assert config.load().page_size == 77
    (config.config_dir() / "config.json").write_text("{hỏng", "utf-8")
    assert config.load() == config.Settings()
    assert (config.config_dir() / "config.hong.json").exists()


def test_make_spec(tmp_path):
    profile = config.Profile(user="apps", host="h", target="UAT", use_sid=True)
    assert "(SID=UAT)" in make_spec(profile, "x", "").descriptor
    path = tmp_path / "tnsnames.ora"
    path.write_text("UAT=(DESCRIPTION=(ADDRESS=(HOST=h)(PORT=1))(CONNECT_DATA=(SID=S)))", "utf-8")
    tns_profile = config.Profile(user="apps", mode="tns", tns_alias="uat")
    assert "(SID=S)" in make_spec(tns_profile, "x", str(path)).descriptor
    with pytest.raises(ValueError):
        make_spec(config.Profile(user="apps", mode="tns", tns_alias="khac"), "x", str(path))


@pytest.fixture
def old_password(database):
    database.fail_connect = DbError("DPY-3015: password verifier type 0x939 is not supported by python-oracledb in thin mode")


def test_long_message_does_not_squeeze_fields(dialog, wait, old_password):
    dialog.host.clear()
    dialog.host.setText("uat.local")
    dialog._connect()
    wait(lambda: not dialog._working)
    for field in (dialog.host, dialog.target, dialog.user, dialog.role):
        assert field.height() >= field.sizeHint().height()


def test_offers_instant_client_then_restart(dialog, wait, old_password, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QFileDialog

    dialog._connect()
    wait(lambda: not dialog._working)
    assert dialog.client_button.isVisible() and not dialog.restart_button.isVisible()
    folder = client_folder(tmp_path / "instantclient_19_31")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: folder)
    dialog.client_button.click()
    assert config.load().instant_client == folder
    dialog.restart_button.click()
    assert dialog.result() == LoginDialog.RESTART


def test_client_in_app_folder_is_found():
    settings = config.Settings()
    assert config.instant_client(settings) == ""
    folder = client_folder(config.data_dir() / "instantclient_19_31")
    assert config.instant_client(settings) == folder
    settings.instant_client = "/khac"
    assert config.instant_client(settings) == "/khac"


def test_saved_message_stays_on_screen(dialog, passwords):
    dialog._save()
    assert "Đã lưu" in dialog.banner.text()


def test_only_tns_name_is_chosen_for_the_user(app, database, passwords, wait):
    entry = "UAT = (DESCRIPTION = (ADDRESS = (HOST = db.local)(PORT = 1526)) (CONNECT_DATA = (SERVICE_NAME = uat)))"
    config.config_dir().mkdir(parents=True, exist_ok=True)
    (config.config_dir() / "tnsnames.ora").write_text(entry, "utf-8")
    dialog = LoginDialog(Workspace(config.Settings(), database))
    dialog.user.setText("apps")
    dialog.password.setText("x")
    dialog.by_tns.click()
    assert dialog.alias.currentText() == "UAT"
    assert "db.local:1526/uat" in dialog.tns_address.text()
    dialog._connect()
    wait(lambda: dialog.workspace.is_connected)
    dialog.workspace.disconnect()
    discard(dialog)


def test_connection_test_changes_nothing(dialog, wait, database, passwords):
    dialog.save_password.setChecked(True)
    dialog.test_button.click()
    assert not dialog.connect_button.isEnabled() and not dialog.side.isEnabled()
    wait(lambda: not dialog._working)
    text = dialog.banner.text()
    assert "thành công" in text and "UAT" in text and "ebs-uat-db" in text and "19.0.0.0.0" in text and "APPS" in text
    assert dialog.isVisible() and dialog.connect_button.isEnabled() and dialog.side.isEnabled()
    assert not dialog.workspace.is_connected and database.open_connections == database.open_cursors == 0
    assert passwords == {} and not (config.config_dir() / "config.json").exists()


def test_connection_test_logs_in_only_once_when_refused(dialog, wait, database):
    """Thử lại nhiều lần với mật khẩu sai có thể làm khóa tài khoản."""
    database.fail_connect = DbError("ORA-01017: invalid username/password; logon denied")
    dialog.test_button.click()
    dialog.test_button.click()
    wait(lambda: not dialog._working)
    assert database.logins == 1 and "Sai user hoặc mật khẩu" in dialog.banner.text()
    assert dialog.connect_button.isDefault()
    assert dialog.test_button.isEnabled() and dialog.test_button.text() == "Kiểm tra kết nối"


def test_connection_test_needs_a_password_and_a_target(dialog, database):
    dialog.password.clear()
    dialog.test_button.click()
    assert "Chưa nhập mật khẩu" in dialog.banner.text()
    dialog.password.setText("x")
    dialog.target.clear()
    dialog.test_button.click()
    assert "Chưa nhập" in dialog.banner.text() and not dialog._working and database.logins == 0


def test_connection_test_keeps_the_current_session(window, wait, database, passwords):
    session = window.workspace.main
    dialog = LoginDialog(window.workspace)
    for field, text in ((dialog.user, "ont"), (dialog.password, "x"), (dialog.host, "uat.local"), (dialog.target, "UAT")):
        field.setText(text)
    dialog.test_button.click()
    wait(lambda: not dialog._working)
    assert "user ONT" in dialog.banner.text()
    assert window.workspace.main is session and session.alive and database.open_connections == 2
    discard(dialog)


@pytest.fixture
def vault(monkeypatch):
    """Khóa hệ thống giả, theo đúng cách thư viện keyring trả lời."""
    import keyring
    from keyring.errors import PasswordDeleteError

    items = {}

    def delete(service, key):
        if (service, key) not in items:
            raise PasswordDeleteError(key)
        del items[service, key]

    monkeypatch.setattr(keyring, "get_password", lambda service, key: items.get((service, key)))
    monkeypatch.setattr(keyring, "set_password", lambda service, key, value: items.update({(service, key): value}))
    monkeypatch.setattr(keyring, "delete_password", delete)
    return items


def test_password_is_kept_per_connection_and_user(vault):
    profile = config.Profile(user="apps", save_password=True)
    assert config.PasswordStore.get(profile) == ""
    config.PasswordStore.set(profile, "moi")
    assert vault == {("ssql", f"{profile.id}:apps"): "moi"} and config.PasswordStore.get(profile) == "moi"
    assert config.PasswordStore.get(config.replace(profile, user="system")) == ""
    config.PasswordStore.delete(profile)
    config.PasswordStore.delete(profile)        # đã xóa rồi thì thôi
    assert vault == {} and config.PasswordStore.get(profile) == ""


# --- Hủy lúc đang chờ, và rời kết nối đang dùng

def test_cancel_while_connecting(dialog, wait, database):
    """Máy chủ không trả lời: bấm Hủy là sửa được địa chỉ ngay, câu trả lời về muộn không có tác dụng."""
    import threading

    database.gate = threading.Event()
    dialog.connect_button.click()
    assert dialog.close_button.text() == "Hủy" and dialog.connect_button.text() == "Đang kết nối…" and not dialog.side.isEnabled()
    dialog.close_button.click()
    assert dialog.isVisible() and dialog.close_button.text() == "Đóng" and dialog.connect_button.isEnabled()
    assert dialog.banner.text() == "Đã hủy."
    dialog.host.setText("khac.local")
    late, database.gate = database.gate, None
    dialog.connect_button.click()
    wait(lambda: dialog.workspace.is_connected)
    late.set()
    wait(lambda: database.logins == 4 and database.open_connections == 2)
    assert "khac.local" in dialog.workspace.main.connection.place and dialog.result() == 1


def test_escape_while_testing(dialog, wait, database):
    import threading

    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    database.gate = threading.Event()
    dialog.test_button.click()
    assert dialog.test_button.text() == "Đang kiểm tra…"
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    database.gate.set()
    wait(lambda: database.logins == 1 and database.open_connections == 0)
    QTest.qWait(20)
    assert dialog.banner.text() == "Đã hủy." and dialog.isVisible()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()


def test_leaving_is_asked_only_when_connecting(app, database, passwords, wait):
    workspace = Workspace(config.Settings(), database)
    asked = []

    def filled():
        dialog = LoginDialog(workspace, None, lambda: asked.append(True) or False)
        for field, text in ((dialog.user, "apps"), (dialog.password, "x"), (dialog.host, "h"), (dialog.target, "UAT")):
            field.setText(text)
        return dialog

    first = filled()
    first.connect_button.click()       # chưa có kết nối nào để rời
    wait(lambda: workspace.is_connected)
    assert not asked
    discard(first)
    dialog = filled()
    before, logins = workspace.main, database.logins
    dialog.test_button.click()
    wait(lambda: database.logins == logins + 1 and dialog.test_button.isEnabled())
    assert not asked
    dialog.connect_button.click()
    assert asked == [True] and workspace.main is before and database.logins == logins + 1 and dialog.connect_button.isEnabled()
    workspace.disconnect()
    discard(dialog)


def test_login_from_the_main_window(window, wait, monkeypatch, database):
    """Đang có thay đổi chưa commit: mở hộp thoại thì chưa hỏi, bấm Kết nối mới hỏi."""
    from ssql.ui import windows as windows_module

    tab = window.new_sql("update t set a = 1")
    tab.execute()
    wait(lambda: window.workspace.main.pending)
    asked = []
    monkeypatch.setattr(windows_module, "choose", lambda *a, **k: asked.append(a[1]) or 1)
    monkeypatch.setattr(config.PasswordStore, "get", staticmethod(lambda p: ""))

    def use(dialog):
        assert not asked
        dialog.user.setText("apps")
        dialog.password.setText("x")
        dialog.host.setText("prod.local")
        dialog.target.setText("PROD")
        dialog.connect_button.click()
        wait(dialog.result)
        return dialog.result()

    monkeypatch.setattr(LoginDialog, "exec", use)
    window.login()
    assert asked == ["Đổi kết nối"] and database.commits == 1 and "PROD" in window.workspace.main.connection.place


def test_profiles_saved_in_another_window_appear(app, database, passwords):
    first, second = config.load(), config.load()
    first.profiles.append(config.Profile(name="PROD", user="a"))
    config.save(first)
    dialog = LoginDialog(Workspace(second, database))
    assert [dialog.saved.item(i).text() for i in range(dialog.saved.count())] == ["PROD"]
    discard(dialog)


def test_settings_that_cannot_be_saved_do_not_block_the_connection(dialog, wait, monkeypatch):
    monkeypatch.setattr(config, "try_save", lambda settings: "Không lưu được cấu hình: đĩa đầy")
    dialog._save()
    assert "đĩa đầy" in dialog.banner.text()
    dialog.connect_button.click()
    wait(lambda: dialog.workspace.is_connected)


def test_remove_a_profile(dialog, passwords, monkeypatch):
    from ssql.ui import dialogs

    dialog.save_password.setChecked(True)
    profile = dialog._save()
    assert passwords == {profile.id: "bi_mat_123"}
    monkeypatch.setattr(dialogs, "choose", lambda *a, **k: -1)
    dialog.remove.click()
    assert dialog.saved.count() == 1
    monkeypatch.setattr(dialogs, "choose", lambda *a, **k: 0)
    dialog.remove.click()
    assert dialog.saved.count() == 0 and passwords == {} and dialog.user.text() == "" and not config.load().profiles


def test_wrong_details_are_explained_before_connecting(dialog, database):
    for host, target, words in (("", "UAT", "Chưa nhập máy chủ"), ("h", "", "Chưa nhập service name"), ("h x", "UAT", "không hợp lệ")):
        dialog.host.setText(host)
        dialog.target.setText(target)
        dialog.test_button.click()
        assert words in dialog.banner.text() and dialog.test_button.isEnabled()
    assert database.logins == 0
