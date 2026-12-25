#!/bin/bash
# Cài sSQL cho riêng tài khoản đang dùng. Không cần sudo.
# Chạy lại lệnh này để cập nhật; cấu hình và bản nháp được giữ nguyên.
set -euo pipefail

if [ "$(id -u)" = 0 ]; then
    echo "Đừng chạy bằng sudo. Chạy: bash install.sh"
    exit 1
fi
if [ "$(uname -m)" != x86_64 ] || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    echo "Cần Ubuntu 22.04 trở lên, bản 64-bit (x86_64), với Python 3.10 trở lên."
    exit 1
fi

SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
TARGET="$DATA/ssql"
BIN="$HOME/.local/bin"
COMMAND="$BIN/ssql"
PIP_NAME="pip-26.3.1-py3-none-any.whl"
PIP_URL="https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/$PIP_NAME"
PIP_SHA256="5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"

echo "=== 1/3: Chuẩn bị Python riêng cho ứng dụng ==="
mkdir -p "$TARGET/app" "$BIN"
VERSION="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
if [ ! -x "$TARGET/venv/bin/python" ] || [ ! -d "$TARGET/venv/lib/python$VERSION" ]; then
    python3 -m venv --clear --without-pip "$TARGET/venv"
fi

echo "=== 2/3: Tải thư viện từ PyPI (khoảng 110 MB trong lần đầu) ==="
if ! "$TARGET/venv/bin/python" -m pip --version >/dev/null 2>&1; then
    TEMP="$(mktemp -d)"
    trap 'rm -rf "$TEMP"' EXIT
    python3 "$SOURCE/packaging/fetch.py" "$PIP_URL" "$TEMP/$PIP_NAME" "$PIP_SHA256"
    "$TARGET/venv/bin/python" "$TEMP/$PIP_NAME/pip" install --quiet --no-index "$TEMP/$PIP_NAME"
fi
"$TARGET/venv/bin/python" "$SOURCE/packaging/fetch.py" --pip install --disable-pip-version-check --progress-bar off --only-binary :all: -r "$SOURCE/requirements.txt"

echo "=== 3/3: Chép ứng dụng và tạo lối tắt ==="
rm -rf "$TARGET/app/moi"
cp -r "$SOURCE/ssql" "$TARGET/app/moi"
find "$TARGET/app/moi" -name __pycache__ -type d -prune -exec rm -rf {} +
rm -rf "$TARGET/app/ssql"
mv "$TARGET/app/moi" "$TARGET/app/ssql"

cat > "$COMMAND" <<EOF
#!/bin/sh
export PYTHONPATH="$TARGET/app"
exec "$TARGET/venv/bin/python" -m ssql "\$@"
EOF
chmod +x "$COMMAND"

install -Dm644 "$SOURCE/packaging/ssql.svg" "$DATA/icons/hicolor/scalable/apps/ssql.svg"
touch "$DATA/icons/hicolor"     # báo cho GNOME nạp lại biểu tượng
mkdir -p "$DATA/applications"
sed "s|@EXEC@|$COMMAND|" "$SOURCE/packaging/ssql.desktop" > "$DATA/applications/ssql.desktop"

command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" || true

"$COMMAND" --version
if [ "${XDG_SESSION_TYPE:-}" = x11 ] && [[ "$(PATH="$PATH:/usr/sbin:/sbin" ldconfig -p)" != *libxcb-cursor.so.0* ]]; then
    echo "Phiên đăng nhập X11 cần thêm một gói của Ubuntu. Hãy chạy: sudo apt install libxcb-cursor0"
fi
echo "XONG. Mở menu ứng dụng và gõ: sSQL"
