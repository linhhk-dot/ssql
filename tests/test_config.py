"""Cấu hình: đọc file hỏng hoặc bị sửa tay, và hai cửa sổ cùng lưu."""

import json

import pytest

from conftest import client_folder
from ssql import config, system
from ssql.config import Profile, Settings


def path():
    return config.config_dir() / "config.json"


def write(raw):
    path().parent.mkdir(parents=True, exist_ok=True)
    path().write_text(raw if isinstance(raw, str) else json.dumps(raw), "utf-8")


def names(settings):
    return [profile.name for profile in settings.profiles]


@pytest.fixture
def two():
    """Hai cửa sổ cùng đọc một file có hai kết nối."""
    config.save(Settings(font_size=11, profiles=[Profile(name="DEV", user="a"), Profile(name="UAT", user="b")]))
    return config.load(), config.load()


def test_each_window_keeps_what_the_other_saved(two):
    first, second = two
    first.profiles.append(Profile(name="PROD", user="c"))
    first.page_size = 500
    config.save(first)
    second.font_size = 14
    second.profiles.append(Profile(name="TEST", user="d"))
    config.save(second)
    saved = config.load()
    assert names(saved) == ["DEV", "UAT", "TEST", "PROD"]
    assert (saved.page_size, saved.font_size) == (500, 14)
    assert names(second) == names(saved)        # cửa sổ thứ hai thấy luôn kết nối mới


def test_edits_and_removals_in_two_windows(two):
    first, second = two
    first.profiles[0] = config.replace(first.profiles[0], host="moi.local")
    config.save(first)
    del second.profiles[1]
    config.save(second)
    saved = config.load()
    assert names(saved) == ["DEV"] and saved.profiles[0].host == "moi.local"
    config.save(first)      # cửa sổ kia lưu lần nữa thì kết nối đã xóa không sống lại
    assert names(config.load()) == ["DEV"] and names(first) == ["DEV"]


def test_edit_wins_over_removal_elsewhere(two):
    first, second = two
    del first.profiles[0]
    config.save(first)
    second.profiles[0] = config.replace(second.profiles[0], host="moi.local")
    config.save(second)
    assert "DEV" in names(config.load())


def test_saving_twice_keeps_the_other_windows_value(two):
    first, second = two
    second.appearance = "dark"
    config.save(second)
    config.save(first)
    config.save(first)
    assert config.load().appearance == "dark" and first.appearance == "light"


def test_refresh_shows_profiles_saved_elsewhere(two):
    first, second = two
    first.profiles.append(Profile(name="PROD"))
    config.save(first)
    config.refresh_profiles(second)
    assert names(second) == ["DEV", "UAT", "PROD"]
    config.save(second)
    assert names(config.load()) == ["DEV", "UAT", "PROD"]
    path().unlink()
    config.refresh_profiles(second)     # không có file thì giữ danh sách đang có
    assert names(second) == ["DEV", "UAT", "PROD"]


def test_file_deleted_or_broken_while_open(two):
    first, _ = two
    path().unlink()
    config.save(first)
    assert names(config.load()) == ["DEV", "UAT"]
    write("{hỏng")
    config.save(first)
    assert names(config.load()) == ["DEV", "UAT"]


def test_values_edited_by_hand():
    write({
        "page_size": 0, "font_size": "to", "appearance": "tim", "auto_complete": 1, "la": True, "tns_file": None,
        "profiles": [
            {"name": "A", "environment": "PRODUCTION", "port": 99999999, "mode": "x", "driver": "y", "role": "z", "read_only": "co"},
            {"name": "B", "port": "1521"},
        ],
    })
    settings = config.load()
    assert (settings.page_size, settings.font_size, settings.appearance, settings.auto_complete, settings.tns_file) == (20, 11, "light", True, "")
    first, second = settings.profiles
    assert (first.environment, first.port, first.mode, first.driver, first.role, first.read_only) == ("PROD", 65535, "basic", "auto", "", False)
    assert (second.environment, second.port) == ("DEV", 1521)
    assert first.id != second.id


@pytest.mark.parametrize("raw", ["", "[]", "null", "{hỏng", '{"profiles": [1]}', "\x00\x01"])
def test_broken_file_is_kept_aside(raw):
    write(raw)
    assert config.load() == Settings()
    assert (config.config_dir() / "config.hong.json").read_text("utf-8") == raw


def test_password_is_never_written(two):
    config.save(two[0])
    assert "password" not in path().read_text("utf-8").replace("save_password", "")


def test_full_disk_is_reported_not_raised(monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")

    settings = config.load()
    monkeypatch.setattr(system.tempfile, "mkstemp", full)
    assert config.try_save(settings) == "Không lưu được cấu hình: No space left on device"
    monkeypatch.undo()


def test_title():
    assert Profile(name="X", user="a").title == "X"
    assert Profile(user="a", target="UAT", host="h").title == "a@UAT"
    assert Profile(user="a", tns_alias="T", target="UAT").title == "a@T"


def test_window_that_hangs_while_saving(two, monkeypatch):
    """Cửa sổ kia giữ khóa mãi không nhả thì vẫn phải lưu được, chỉ chờ có hạn."""
    waited = []
    monkeypatch.setattr(system, "lock", lambda path, wait=0: waited.append(wait))
    first, _ = two
    first.font_size = 20
    config.save(first)
    assert config.load().font_size == 20 and 0 < waited[0] <= 5


def test_newest_instant_client_wins():
    import os

    for name, age in (("instantclient_21_1", 200), ("instantclient_19_31", 100)):
        os.utime(client_folder(config.data_dir() / name), (1_700_000_000 - age, 1_700_000_000 - age))
    assert config.instant_client(Settings()).endswith("instantclient_19_31")
