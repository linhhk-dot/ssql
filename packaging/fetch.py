"""Tải file hoặc chạy pip, thử IPv4 trước.

Có mạng cấp địa chỉ IPv6 nhưng IPv6 không thông. Python thử lần lượt từng địa
chỉ và chờ hết giờ mỗi lần, làm việc cài đặt đứng yên nhiều phút.

    fetch.py URL FILE SHA256
    fetch.py --pip THAM_SO_CUA_PIP...
"""

import hashlib
import runpy
import socket
import sys
import urllib.request

_original = socket.getaddrinfo


def _ipv4_first(*args, **kwargs):
    return sorted(_original(*args, **kwargs), key=lambda item: item[0] != socket.AF_INET)


socket.getaddrinfo = _ipv4_first

if sys.argv[1] == "--pip":
    sys.argv = ["pip", *sys.argv[2:]]
    runpy.run_module("pip", run_name="__main__")
else:
    url, target, expected = sys.argv[1:4]
    with urllib.request.urlopen(url, timeout=30) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != expected:
        sys.exit("File tải về không khớp mã kiểm tra, dừng lại.")
    with open(target, "wb") as stream:
        stream.write(content)
