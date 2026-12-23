"""Run on Windows against a built ZIP with pytest tools/check_portable.py."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import time
import zipfile

from build_portable import ARCHIVE_NAME, NAME


ARCHIVE = Path(os.environ.get("SCANNER_ZIP", str(Path("dist") / ARCHIVE_NAME)))


def test_portable_size():
    with zipfile.ZipFile(ARCHIVE) as package:
        unpacked_size = sum(member.file_size for member in package.infolist())
    assert ARCHIVE.stat().st_size <= 54_262_428 // 2
    assert unpacked_size <= 135_653_447 // 2


def test_extracted_desktop(tmp_path):
    with zipfile.ZipFile(ARCHIVE) as package:
        package.extractall(tmp_path)
    folder = tmp_path / NAME
    env = {"SystemRoot": os.environ["SystemRoot"], "PATH": os.environ["SystemRoot"] + r"\System32",
           "TEMP": str(tmp_path), "TMP": str(tmp_path)}
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    with subprocess.Popen([folder / f"{NAME}.exe"], cwd=tmp_path, env=env) as app:
        try:
            for _ in range(200):
                assert app.poll() is None
                hwnd = ctypes.c_void_p(user.FindWindowW(None, "ComfyUI 工作流扫描器"))
                pid = ctypes.c_ulong()
                user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == app.pid and user.IsWindowVisible(hwnd):
                    break
                time.sleep(.1)
            else:
                raise AssertionError("No scanner window")
            user.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            assert app.wait(timeout=10) == 0
        finally:
            if app.poll() is None:
                app.kill()
    settings = json.loads((folder / "settings.json").read_bytes())
    assert settings["theme"] == "跟随系统"
