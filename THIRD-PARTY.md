# Thành phần của bên thứ ba

sSQL dùng các thư viện dưới đây. Trên Ubuntu, `install.sh` tải chúng từ PyPI. Bản đóng gói cho Windows có sẵn chúng, kèm nguyên văn giấy phép trong thư mục `licenses`. Số phiên bản nằm trong [requirements.txt](requirements.txt).

| Thành phần | Giấy phép | Mã nguồn |
| --- | --- | --- |
| Python | PSF-2.0 | <https://www.python.org/downloads/source/> |
| Qt 6 (gói PyQt6-Qt6) | LGPL-3.0 | <https://download.qt.io/archive/qt/> |
| PyQt6 | GPL-3.0 | <https://pypi.org/project/PyQt6/#files> |
| PyQt6-sip | BSD-2-Clause | <https://pypi.org/project/PyQt6-sip/#files> |
| QScintilla, PyQt6-QScintilla | GPL-3.0 | <https://pypi.org/project/PyQt6-QScintilla/#files> |
| python-oracledb, ODPI-C | UPL-1.0 hoặc Apache-2.0 | <https://github.com/oracle/python-oracledb> |
| cryptography (có OpenSSL bên trong) | Apache-2.0 hoặc BSD-3-Clause; OpenSSL: Apache-2.0 | <https://github.com/pyca/cryptography> |
| cffi, pycparser | MIT-0; BSD-3-Clause | <https://github.com/python-cffi/cffi>, <https://github.com/eliben/pycparser> |
| keyring, jaraco.classes, jaraco.context, jaraco.functools, more-itertools | MIT | <https://github.com/jaraco>, <https://github.com/more-itertools/more-itertools> |
| pywin32-ctypes (chỉ Windows) | BSD-3-Clause | <https://github.com/enthought/pywin32-ctypes> |
| SecretStorage, jeepney (chỉ Linux) | BSD-3-Clause; MIT | <https://github.com/mitya57/secretstorage>, <https://gitlab.com/takluyver/jeepney> |
| openpyxl, et_xmlfile | MIT | <https://foss.heptapod.net/openpyxl> |
| typing_extensions | PSF-2.0 | <https://github.com/python/typing_extensions> |
| PyInstaller (phần khởi động trong sSQL.exe) | GPL-2.0, có ngoại lệ cho chương trình được đóng gói | <https://github.com/pyinstaller/pyinstaller> |

PyQt6 và QScintilla dùng giấy phép GPL-3.0, nên cả sSQL cũng phát hành theo [GPL-3.0](LICENSE).

Oracle Instant Client không nằm trong sSQL. Ai cần thì tự tải từ trang của Oracle và theo điều khoản của Oracle.

Giao diện theo phong cách Redwood; các mã màu lấy từ Oracle JET (UPL-1.0). Hình minh họa và biểu tượng là tự vẽ. Oracle, PL/SQL Developer và Toad là nhãn hiệu của chủ sở hữu tương ứng; sSQL không phải sản phẩm của họ và không liên kết với họ.
