"""Bản nháp: nhiều cửa sổ, cửa sổ bị sập và file hỏng."""

import json
import subprocess
import sys

import pytest

from ssql import system
from ssql.drafts import Drafts


def draft(text, title="SQL 1"):
    return {"title": title, "text": text}


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "nhap"


@pytest.fixture
def opened(folder):
    """Mở thêm một cửa sổ; trả về (kho nháp, các nháp nó nhận)."""
    made = []

    def start():
        drafts = Drafts(folder)
        made.append(drafts)
        return drafts, drafts.take()

    yield start
    for drafts in made:
        drafts.close()


def files(folder):
    return sorted(path.name for path in folder.iterdir() if path.suffix != ".lock")


def test_next_start_gets_the_drafts_back(opened, folder):
    first, found = opened()
    assert found == []
    first.save([draft("select 'nháp'"), draft("b", "SQL 2")])
    first.close()
    assert opened()[1] == [draft("select 'nháp'"), draft("b", "SQL 2")]


def test_two_windows_do_not_overwrite_each_other(opened, folder):
    first, _ = opened()
    second, found = opened()
    first.save([draft("a")])
    second.save([draft("b")])
    first.save([draft("a2")])
    assert found == [] and files(folder) == ["nhap-1.json", "nhap-2.json"]
    second.close()
    first.close()
    third, found = opened()
    assert found == [draft("a2"), draft("b")]
    assert files(folder) == ["nhap-1.json", "nhap-2.json"]      # chưa ghi lại thì chưa bỏ gì
    third.save(found)
    assert files(folder) == ["nhap-1.json"]
    fourth, found = opened()        # cửa sổ thứ ba đang giữ nháp của nó
    assert found == []


def test_window_that_crashed(opened, folder):
    """Tiến trình bị giết ngang thì hệ điều hành nhả khóa, cửa sổ sau nhận nháp."""
    script = (
        "import sys, pathlib, os\nfrom ssql.drafts import Drafts\n"
        "d = Drafts(pathlib.Path(sys.argv[1])); d.take(); d.save([{'title': 'SQL 9', 'text': 'dang go'}])\n"
        "print('xong', flush=True); sys.stdin.read()\n"
    )
    other = subprocess.Popen([sys.executable, "-c", script, str(folder)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline() == "xong\n"
        first, found = opened()
        assert found == []
        first.save([draft("cua toi")])
        first.close()
        other.kill()
        other.wait()
        assert opened()[1] == [draft("dang go", "SQL 9"), draft("cua toi")]
    finally:
        other.kill()
        other.communicate()


@pytest.mark.parametrize("raw, kept", [
    ("{hỏng", []), ("null", []), ("3", []), ('{"title": "a", "chu": "b"}', []),
    ('[{"title": "SQL 1", "text": "còn"}, {"title": "SQL 2"}, 5, {"title": 1, "text": "x"}]', [draft("còn")]),
])
def test_broken_file_does_not_stop_the_start(opened, folder, raw, kept):
    folder.mkdir()
    (folder / "nhap-1.json").write_text(raw, "utf-8")
    drafts, found = opened()
    assert found == kept
    assert (folder / "nhap-1.hong.json").read_text("utf-8") == raw      # vẫn cứu được bằng tay
    drafts.save([draft("mới")])
    drafts.close()
    assert opened()[1] == [draft("mới")]


def test_unchanged_drafts_are_not_written_again(opened, folder):
    drafts, _ = opened()
    drafts.save([draft("a")])
    path = folder / "nhap-1.json"
    before = path.stat().st_ino
    drafts.save([draft("a")])
    assert path.stat().st_ino == before
    drafts.save([])
    assert json.loads(path.read_text("utf-8")) == []


def test_failure_is_an_oserror_and_loses_nothing(opened, folder, tmp_path, monkeypatch):
    with pytest.raises(OSError):
        Drafts(folder).save([draft("a")])       # chưa nhận ngăn nào
    blocked = tmp_path / "file"
    blocked.touch()
    with pytest.raises(OSError):
        Drafts(blocked).take()
    folder.mkdir()
    (folder / "nhap-2.json").write_text(json.dumps([draft("của cửa sổ kia")]), "utf-8")
    drafts, found = opened()
    def full(*a, **k):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(system.tempfile, "mkstemp", full)
        with pytest.raises(OSError):
            drafts.save(found)
    assert (folder / "nhap-2.json").exists()
    drafts.save(found)
    assert not (folder / "nhap-2.json").exists()


def test_odd_text_survives(opened):
    first, _ = opened()
    text = "select 'Đặng “ngoặc” \\ \t 😀'\r\nfrom dual\x00"
    first.save([draft(text)])
    first.save([draft(text), draft("\ud800")])      # nửa ký tự, không ghi được thành UTF-8
    first.close()
    assert opened()[1] == [draft(text), draft("?")]
