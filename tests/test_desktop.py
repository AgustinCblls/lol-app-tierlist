"""Prueba de integración de la interfaz real con un puente local sin cliente ni red."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize("width", [1080, 1340])
def test_desktop_navigation(tmp_path, width):
    chrome = shutil.which("chromium") or shutil.which("google-chrome") or next((str(f) for f in [
        Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
    ] if f.is_file()), None)
    if not chrome:
        pytest.skip("Se requiere Chrome o Edge para la prueba de interfaz")
    gui = tmp_path / "gui"
    shutil.copytree(Path(__file__).parents[1] / "gui", gui)
    page = gui / "index.html"
    html = page.read_text(encoding="utf8")
    checks = Path(__file__).with_name("desktop_checks.js").read_text(encoding="utf8")
    html = html.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
        content="default-src 'self' 'unsafe-inline' data:; connect-src 'none'; img-src 'self' data:">""")
    page.write_text(html.replace("</body>", "<script>" + checks + "</script></body>"), encoding="utf8")
    result = subprocess.run([chrome, "--headless", "--disable-gpu", "--no-first-run",
                             "--disable-background-networking", "--no-default-browser-check",
                             "--user-data-dir=" + str(tmp_path / "browser"),
                             f"--window-size={width},800", "--virtual-time-budget=3500", "--dump-dom",
                             page.as_uri()], capture_output=True, timeout=35, encoding="utf8", errors="replace")
    assert result.returncode == 0, result.stderr[-800:]
    assert '<output id="check">OK</output>' in result.stdout, result.stdout.split('<output id="check">')[-1][:800]
