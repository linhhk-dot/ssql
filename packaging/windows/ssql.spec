# Cách PyInstaller đóng gói sSQL. Gọi qua packaging/windows/build.py.
import subprocess
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parents[1]
sys.path.insert(0, str(ROOT))
from ssql import APP_NAME, __version__


def used_by_the_driver():
    """Module mà phần biên dịch sẵn của oracledb tự gọi. PyInstaller không đọc được mã máy, nên cứ chạy thử rồi xem đã nạp những gì."""
    code = ("import sys\n"
            "before = set(sys.modules)\n"
            "import oracledb\n"
            "try: oracledb.connect(user='x', password='x', dsn='127.0.0.1:1/x')\n"
            "except oracledb.Error: pass\n"
            "specs = [getattr(module, '__spec__', None) for name, module in sys.modules.items() if name not in before]\n"
            "print(*sorted({spec.name for spec in specs if spec}))")
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()


hidden = used_by_the_driver()
if sys.platform == "win32":
    from PyInstaller.utils.hooks import collect_submodules
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )

    hidden += collect_submodules("win32ctypes.core")    # keyring dùng để gọi Credential Manager
    numbers = tuple(map(int, __version__.split("."))) + (0,)
    texts = {
        "ProductName": APP_NAME, "FileDescription": "sSQL - SQL và PL/SQL cho Oracle", "ProductVersion": __version__,
        "FileVersion": __version__, "OriginalFilename": "sSQL.exe", "LegalCopyright": "GPL-3.0",
    }
    version = VSVersionInfo(ffi=FixedFileInfo(filevers=numbers, prodvers=numbers), kids=[
        StringFileInfo([StringTable("042A04B0", [StringStruct(*item) for item in texts.items()])]),     # 042A: tiếng Việt
        VarFileInfo([VarStruct("Translation", [0x042A, 0x04B0])]),
    ])
else:
    version = None      # chỉ để thử file này trên Linux

analysis = Analysis(
    [str(ROOT / "packaging" / "windows" / "start.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "ssql" / "ui" / "assets"), "ssql/ui/assets")],
    hiddenimports=hidden,
    excludes=["tkinter"],
)
# Bộ vẽ OpenGL bằng phần mềm nặng 20 MB, chỉ Qt Quick mới cần.
analysis.binaries = [item for item in analysis.binaries if Path(item[0]).name.lower() not in ("opengl32sw.dll", "d3dcompiler_47.dll")]
program = EXE(
    PYZ(analysis.pure), analysis.scripts, exclude_binaries=True, name=APP_NAME, console=False, upx=False,
    icon=str(ROOT / "build" / "ssql.ico") if sys.platform == "win32" else None, version=version,
)
COLLECT(program, analysis.binaries, analysis.datas, name=APP_NAME, upx=False)
