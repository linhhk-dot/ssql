"""Phần đóng gói cho Windows, những chỗ thử được trên mọi hệ."""

import importlib.util
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from PyQt6.QtGui import QImageReader

import ssql

WINDOWS = Path(__file__).parents[1] / "packaging" / "windows"


@pytest.fixture
def build():
    spec = importlib.util.spec_from_file_location("ssql_build", WINDOWS / "build.py")
    module = importlib.util.module_from_spec(spec)
    path = list(sys.path)
    spec.loader.exec_module(module)
    yield module
    sys.path[:] = path


def test_the_check_of_the_packaged_program_passes_from_source(tmp_path):
    """sSQL.exe --check phải theo kịp mã nguồn, vì đó là lần thử duy nhất của bản đóng gói."""
    done = subprocess.run(
        [sys.executable, str(WINDOWS / "start.py"), "--check", str(tmp_path / "ra")], timeout=120, capture_output=True, text=True, encoding="utf-8",
        env=os.environ | {"PYTHONPATH": str(WINDOWS.parents[1]), "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring", "QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1"},
    )
    report = (tmp_path / "ra" / "ket-qua.txt").read_text("utf-8").splitlines()
    assert done.returncode == 0, "\n".join([*report, done.stderr])
    assert report[0].startswith(f"sSQL {ssql.__version__}, Python ")
    assert [line.split(":")[0] for line in report[1:]] == ["ok    driver Oracle", "ok    khóa hệ thống", "ok    Excel", "ok    giao diện"]
    assert {path.name for path in (tmp_path / "ra").glob("*.png")} == {"cua-so.png", "dang-nhap.png"}


def test_the_icon_holds_every_size_windows_asks_for(app, build, tmp_path):
    target = tmp_path / "ssql.ico"
    build.make_icon(WINDOWS.parent / "ssql.svg", target)
    reader = QImageReader(str(target))
    sizes = []
    for index in range(reader.imageCount()):
        assert reader.jumpToImage(index)
        image = reader.read()
        sizes.append(image.width())
        middle = image.width() // 2
        assert image.pixelColor(middle, middle).red() > 150 and image.pixelColor(0, 0).alpha() == 0      # đúng chiều, nền trong
    assert sizes == [16, 20, 24, 32, 40, 48, 64, 128, 256]
    raw = target.read_bytes()
    for position in range(len(sizes)):
        length, offset = struct.unpack_from("<II", raw, 6 + 16 * position + 8)
        assert raw[offset:offset + 4] == (b"\x89PNG" if sizes[position] == 256 else struct.pack("<I", 40))
        assert offset + length <= len(raw)


def test_the_licences_of_every_bundled_library_are_gathered(build, tmp_path):
    build.gather_licences(tmp_path / "licenses")
    names = {folder.name.rsplit("-", 1)[0].lower().replace("_", "-") for folder in (tmp_path / "licenses").iterdir()}
    assert {"pyqt6", "pyqt6-qt6", "oracledb", "cryptography", "keyring", "openpyxl", "cffi"} <= names
    assert any("THIRD_PARTY" in path.name for path in (tmp_path / "licenses").rglob("*"))      # của driver Oracle


def test_the_program_and_the_project_carry_the_same_version():
    text = (WINDOWS.parents[1] / "pyproject.toml").read_text("utf-8")
    assert f'version = "{ssql.__version__}"' in text
