"""Build the portable Windows ZIP from the checkout containing this script."""
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "ComfyUIWorkflowScanner"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
ARCHIVE_NAME = f"{NAME}-{VERSION}-win-x64-portable.zip"


def trim_qt(app):
    qt = app / "_internal/PySide6"
    # The raster Widgets UI uses the Windows platform and style. Image decoding
    # uses Pillow, and the app has no Qt translator, QML, or OpenGL surfaces.
    keep_plugins = {"platforms/qwindows.dll", "styles/qmodernwindowsstyle.dll"}
    plugins = qt / "plugins"
    for plugin in plugins.rglob("*.dll"):
        if plugin.relative_to(plugins).as_posix() not in keep_plugins:
            plugin.unlink()
    shutil.rmtree(qt / "translations", ignore_errors=True)

    # These libraries were collected for the plugins removed above (or, for
    # opengl32sw, as a fallback for OpenGL). Retain the compiler runtimes.
    for name in ("opengl32sw.dll", "Qt6Network.dll", "Qt6OpenGL.dll", "Qt6Pdf.dll",
                 "Qt6Qml.dll", "Qt6QmlMeta.dll", "Qt6QmlModels.dll", "Qt6QmlWorkerScript.dll",
                 "Qt6Quick.dll", "Qt6Svg.dll", "Qt6VirtualKeyboard.dll"):
        (qt / name).unlink(missing_ok=True)


def build(output):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.version.find("AMD64") < 0:
        raise SystemExit("Requires Windows x64 Python 3.12")
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output) as staging:
        stage = Path(staging)
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--windowed", "--onedir", "--noupx",
            "--name", NAME, "--distpath", stage, "--specpath", stage,
            "--additional-hooks-dir", ROOT / "tools/portable_hooks",
            "--exclude-module", "PySide6.QtNetwork", "--exclude-module", "_ssl",
            "--exclude-module", "_hashlib",
            "--workpath", stage / "work", ROOT / "tools/desktop.py",
        ], cwd=ROOT, env=env, check=True)
        app = stage / NAME
        trim_qt(app)
        licenses = app / "licenses"
        shutil.copytree(ROOT / "licenses", licenses)
        shutil.copy(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
        versions = [f"Python {sys.version.split()[0]}"]
        for name in ("Pillow", "PyInstaller", "PySide6_Essentials", "shiboken6"):
            dist = distribution(name)
            versions.append(f"{name} {dist.version}")
            for item in dist.files:
                if "licenses" in item.parts:
                    destination = licenses / name / Path(*item.parts[2:])
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(item.locate(), destination)
        (licenses / "versions.txt").write_text("\n".join(versions), encoding="utf-8")
        if (ROOT / "LICENSE").is_file():
            shutil.copy(ROOT / "LICENSE", app)
        guide = (ROOT / "docs/portable-use.md").read_text(encoding="utf-8")
        (app / "使用说明.txt").write_text(guide, encoding="utf-8-sig")
        shutil.copy(ROOT / "docs/scan-samples.md", app / "扫描样本.md")
        archive = output / ARCHIVE_NAME
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=9) as package:
            for file in sorted(app.rglob("*")):
                if file.is_file():
                    package.write(file, file.relative_to(stage))
        print(archive)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist")
