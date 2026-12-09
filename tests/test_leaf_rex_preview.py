import runpy
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

import pytest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "leaf-rex"


def test_preview_serves_nested_assets_until_leaf_exits(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text('<img src="images/moon.svg">')
    (tmp_path / "images").mkdir()
    (tmp_path / "images/moon.svg").write_bytes(b"<svg/>")
    address = None

    def visit(command):
        nonlocal address
        leaf, mode, url = command
        assert (leaf, mode) == ("leaf", "browser")
        parts = urlsplit(url)
        assert parts.hostname == "127.0.0.1"
        address = (parts.hostname, parts.port)
        with urlopen(url, timeout=2) as response:
            assert "frame-src 'self'" in response.headers["Content-Security-Policy"]
            assert response.headers["X-DNS-Prefetch-Control"] == "off"
            assert b"images/moon.svg" in response.read()
        with urlopen(f"http://{parts.netloc}/images/moon.svg", timeout=2) as response:
            policy = response.headers["Content-Security-Policy"]
            assert "default-src 'none'" in policy and "script-src 'none'" in policy
            assert "img-src 'self' data:" in policy
            assert response.read() == b"<svg/>"
        return 7

    monkeypatch.setattr(subprocess, "call", visit)
    open_preview = runpy.run_path(str(EXAMPLE / "preview.py"))["open_preview"]
    assert open_preview("leaf", str(tmp_path)) == 7
    assert address is not None
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(address, timeout=2)
