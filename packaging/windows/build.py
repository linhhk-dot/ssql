"""Đóng gói sSQL cho Windows: dist/sSQL-<bản>-windows.zip, thêm dist/sSQL-<bản>-setup.exe nếu máy có Inno Setup 6.

    py -m pip install -r requirements.txt -r packaging/windows/requirements.txt
    py packaging/windows/build.py
"""

import importlib.metadata as metadata
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD, DIST = ROOT / "build", ROOT / "dist"
APP = DIST / "sSQL"
sys.path.insert(0, str(ROOT))


def make_icon(source: Path, target: Path) -> None:
    """File .ico nhiều cỡ. Cỡ 256 ghi kiểu PNG, cỡ nhỏ hơn ghi kiểu BMP vì có chỗ của Windows chỉ đọc được kiểu này."""
    from PyQt6.QtCore import QBuffer, QByteArray
    from PyQt6.QtGui import QImage, QPainter
    from PyQt6.QtSvg import QSvgRenderer

    drawing, images = QSvgRenderer(str(source)), []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        drawing.render(painter)
        painter.end()
        if size == 256:
            content = QByteArray()
            buffer = QBuffer(content)
            buffer.open(QBuffer.OpenModeFlag.WriteOnly)
            image.save(buffer, "PNG")
            data = bytes(content)
        else:
            rows = b"".join(image.constScanLine(y).asstring(size * 4) for y in reversed(range(size)))
            mask = bytes((size + 31) // 32 * 4 * size)
            data = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0) + rows + mask
        images.append((size % 256, data))
    offset, header = 6 + 16 * len(images), struct.pack("<HHH", 0, 1, len(images))
    for size, data in images:
        header += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    target.write_bytes(header + b"".join(data for _, data in images))


def bundled() -> list[metadata.Distribution]:
    """Các gói trong requirements.txt cùng mọi gói mà chúng cần trên máy này."""
    from packaging.requirements import Requirement

    waiting = [Requirement(line) for line in (ROOT / "requirements.txt").read_text("utf-8").splitlines() if line.strip()]
    found = {}
    while waiting:
        wanted = waiting.pop()
        if wanted.marker is None or wanted.marker.evaluate({"extra": ""}):
            package = metadata.distribution(wanted.name)
            if package.name not in found:
                found[package.name] = package
                waiting += [Requirement(text) for text in package.requires or []]
    return sorted(found.values(), key=lambda package: package.name.lower())


def gather_licences(folder: Path) -> None:
    """Giấy phép của mọi thành phần nằm trong bản đóng gói, lấy từ chính các gói đã cài."""
    folder.mkdir()
    for package in bundled():
        for file in package.files or []:
            if re.match(r"(licen[cs]e|copying|notice|third_party)", file.name, re.I) and ".dist-info" in str(file):
                place = folder / f"{package.name}-{package.version}"
                place.mkdir(exist_ok=True)
                shutil.copyfile(file.locate(), place / file.name)
    for text in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE"):
        if text.is_file():
            (folder / "Python").mkdir(exist_ok=True)
            shutil.copyfile(text, folder / "Python" / text.name)


def try_it(program: Path) -> None:
    folder = BUILD / "check"
    shutil.rmtree(folder, ignore_errors=True)
    code = subprocess.run([str(program), "--check", str(folder)], timeout=180).returncode
    report = folder / "ket-qua.txt"
    print(report.read_text("utf-8") if report.exists() else "Bản đóng gói không ghi được kết quả.", flush=True)
    if code or not report.exists():
        sys.exit(f"Bản đóng gói chạy không đúng (mã {code}).")


def make_installer(version: str) -> None:
    usual = [Path(os.environ.get(name, "")) / "Inno Setup 6" / "ISCC.exe" for name in ("ProgramFiles(x86)", "ProgramFiles")]
    compiler = shutil.which("iscc") or next((str(path) for path in usual if path.is_file()), None)
    if compiler:
        subprocess.run([compiler, "/Qp", f"/DVersion={version}", str(HERE / "ssql.iss")], check=True)
    elif "GITHUB_ACTIONS" in os.environ:
        sys.exit("Máy của GitHub không còn sẵn Inno Setup 6, cần thêm bước cài nó.")
    else:
        print("Máy này không có Inno Setup 6 nên chỉ làm file zip.")


def main() -> None:
    from ssql import __version__ as version

    if os.environ.get("GITHUB_REF_TYPE") == "tag" and os.environ["GITHUB_REF_NAME"] != f"v{version}":
        sys.exit(f"Nhãn {os.environ['GITHUB_REF_NAME']} không khớp bản {version} ghi trong ssql/__init__.py.")
    BUILD.mkdir(exist_ok=True)
    make_icon(ROOT / "packaging" / "ssql.svg", BUILD / "ssql.ico")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"),
                    str(HERE / "ssql.spec")], check=True, cwd=ROOT)
    gather_licences(APP / "licenses")
    for name in ("LICENSE", "README.md", "THIRD-PARTY.md"):
        shutil.copyfile(ROOT / name, APP / (name if "." in name else f"{name}.txt"))
    try_it(next(path for path in (APP / "sSQL.exe", APP / "sSQL") if path.exists()))
    shutil.make_archive(str(DIST / f"sSQL-{version}-windows"), "zip", DIST, APP.name)
    make_installer(version)
    print("Xong:", *(f"{path.name} ({path.stat().st_size / 1e6:.0f} MB)" for path in sorted(DIST.glob(f"sSQL-{version}-*"))))


if __name__ == "__main__":
    main()
