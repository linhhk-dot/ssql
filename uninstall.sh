#!/bin/bash
# Gỡ sSQL. Giữ lại cấu hình (~/.config/ssql) và bản nháp (nhap-1.json, nhap-2.json…).
set -euo pipefail
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -rf "$DATA/ssql/app" "$DATA/ssql/venv" "$DATA/ssql/lib" "$DATA/ssql/oracle"
rm -f "$DATA/ssql/loi.log" "$DATA"/ssql/nhap-*.lock
rm -f "$HOME/.local/bin/ssql" "$DATA/applications/ssql.desktop" \
    "$DATA/icons/hicolor/scalable/apps/ssql.svg"
echo "Đã gỡ. Danh sách kết nối còn ở $CONFIG/ssql, bản nháp ở $DATA/ssql."
if ls -d "$DATA"/ssql/instantclient_* >/dev/null 2>&1; then
    echo "Oracle Instant Client vẫn còn trong $DATA/ssql, xóa tay nếu không dùng nữa."
fi
