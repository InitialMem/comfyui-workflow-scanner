# Build and test on Windows x64

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and use 64-bit Python 3.12. Run these commands from the project root in PowerShell. The lockfile pins the project's Python dependencies.

```powershell
uv sync --locked
uv run --locked comfyui-workflow-scanner
```

Close the source app before running the portable smoke test. Run the source tests with Qt offscreen and then restore the environment for the desktop check.

```powershell
$previousQtPlatform = $env:QT_QPA_PLATFORM
$env:QT_QPA_PLATFORM = "offscreen"
try {
    uv run --locked pytest tests
} finally {
    $env:QT_QPA_PLATFORM = $previousQtPlatform
}
uv run --locked python tools/build_portable.py
uv run --locked pytest tools/check_portable.py
```

The builder writes `dist/ComfyUIWorkflowScanner-<version>-win-x64-portable.zip`, using the version in `pyproject.toml`. To use a different output directory, pass it to `tools/build_portable.py` and set `SCANNER_ZIP` to the resulting ZIP path when running the portable check. The check extracts the archive, launches `ComfyUIWorkflowScanner.exe` with a limited environment, and closes it on the Windows desktop.

## Distribution materials

Include the full archive when distributing a portable copy. It contains the offline guide, the MIT license, and a `licenses` folder with third-party licenses and versions. Qt, PySide6, and shiboken6 are distributed under LGPLv3. The package contains their original shared libraries. Recipients may replace them with compatible modified versions and reverse-engineer the application to debug those modifications as permitted by LGPLv3. [Qt sources](https://download.qt.io/archive/qt/) · [Qt for Python sources](https://download.qt.io/official_releases/QtForPython/)
