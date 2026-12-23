"""Measure scan and gallery behavior against a source checkout in fresh Qt processes."""

import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image, PngImagePlugin, __version__ as pillow_version


COUNT = 1000
WINDOW_SIZE = (1920, 1080)
THUMBNAIL_SIZE = 176
HEARTBEAT_MS = 10
SCROLL_INTERVAL_MS = 1000
SCROLL_FRACTIONS = (0.20, 0.40, 0.60, 0.80, 1.0, 0.0)


def fixture_color(number):
    return tuple(35 + ((number // place) % 10) * 18 for place in (100, 10, 1))


def create_fixture(directory):
    directory.mkdir()
    info = PngImagePlugin.PngInfo()
    info.add_text("workflow", '{"nodes":[],"links":[]}')
    for number in range(COUNT):
        with Image.new("RGB", (1024, 1024), fixture_color(number)) as image:
            image.save(directory / f"sample-{number:04}.png", pnginfo=info)


def peak_resident_bytes():
    if sys.platform != "win32":
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024

    from ctypes import wintypes

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("page_fault_count", wintypes.DWORD),
            ("peak_working_set_size", ctypes.c_size_t),
            ("working_set_size", ctypes.c_size_t),
            ("quota_peak_paged_pool_usage", ctypes.c_size_t),
            ("quota_paged_pool_usage", ctypes.c_size_t),
            ("quota_peak_nonpaged_pool_usage", ctypes.c_size_t),
            ("quota_nonpaged_pool_usage", ctypes.c_size_t),
            ("pagefile_usage", ctypes.c_size_t),
            ("peak_pagefile_usage", ctypes.c_size_t),
        ]

    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    read_counters = ctypes.windll.psapi.GetProcessMemoryInfo
    read_counters.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD)
    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if not read_counters(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError()
    return counters.peak_working_set_size


def run_window(source, directory, program_dir):
    sys.path.insert(0, str(source / "src"))
    sys.argv[:] = [str(program_dir / "scanner.exe")]

    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import QEvent, QEventLoop, QObject, QRect, QTimer, Qt
    from PySide6.QtWidgets import QApplication

    from comfyui_workflow_scanner import MainWindow

    app = QApplication(sys.argv)
    window = MainWindow()
    window.resize(*WINDOW_SIZE)
    window.thumbnail_size.setValue(THUMBNAIL_SIZE)
    window.sort_field.setCurrentText("文件名")
    window.sort_direction.setCurrentText("升序")
    window.directory.setText(str(directory))
    window.show()
    app.processEvents()
    viewport = window.results.viewport()
    if (window.width(), window.height()) != WINDOW_SIZE or viewport.devicePixelRatioF() != 1:
        raise RuntimeError(f"Unexpected geometry: {window.size()}, DPR {viewport.devicePixelRatioF()}")

    def pause(duration_ms):
        loop = QEventLoop()
        QTimer.singleShot(duration_ms, loop.quit)
        loop.exec()

    gaps = []
    finished_at = None
    last_heartbeat = 0.0
    scan_loop = QEventLoop()
    heartbeat = QTimer(timerType=Qt.PreciseTimer, interval=HEARTBEAT_MS)

    def record_gap(now):
        nonlocal last_heartbeat
        gaps.append((now - last_heartbeat) * 1000)
        last_heartbeat = now

    class ScanCompletion(QObject):
        def eventFilter(self, watched, event):
            nonlocal finished_at
            if event.type() == QEvent.EnabledChange and watched.isEnabled():
                finished_at = perf_counter()
                record_gap(finished_at)
                heartbeat.stop()
                scan_loop.quit()
            return False

    completion = ScanCompletion()
    window.start_button.installEventFilter(completion)
    heartbeat.timeout.connect(lambda: record_gap(perf_counter()))
    scan_timeout = QTimer(singleShot=True, interval=120_000)
    scan_timeout.timeout.connect(scan_loop.quit)
    scan_timeout.start()
    heartbeat.start()
    started_at = last_heartbeat = perf_counter()
    window.start_button.click()
    if finished_at is None:
        scan_loop.exec()
    scan_timeout.stop()
    heartbeat.stop()
    window.start_button.removeEventFilter(completion)
    if finished_at is None or not window.summary.text().startswith("扫描完成"):
        window.close()
        raise RuntimeError(f"Scan failed or timed out: {window.summary.text()}")

    gallery = window.results
    model = gallery.model()
    indices = [model.index(row, 0) for row in range(model.rowCount())]

    def visible_samples():
        points = []
        for row, index in enumerate(indices):
            rect = gallery.visualRect(index)
            # Sample only the image interior, below the label overlay and away from card edges.
            image = QRect(rect.x() + 12, rect.y() + 44, THUMBNAIL_SIZE - 8, THUMBNAIL_SIZE - 40)
            visible = image.intersected(viewport.rect())
            if not visible.isEmpty():
                points.append((visible.center(), fixture_color(row)))
        if not points:
            raise RuntimeError("No thumbnail pixels in the visible gallery")
        return points

    def settle(start, frame, samples):
        while True:
            image = frame.toImage()
            if all(
                all(abs(channel - expected) <= 5 for channel, expected in zip(
                    image.pixelColor(point).getRgb()[:3], color))
                for point, color in samples
            ):
                return (perf_counter() - start) * 1000
            if perf_counter() - start > 30:
                raise RuntimeError("Visible thumbnails did not match their filenames within 30 seconds")
            pause(HEARTBEAT_MS)
            frame = viewport.grab()

    initial_ms = settle(finished_at, viewport.grab(), visible_samples())
    scroll = gallery.verticalScrollBar()
    redraw_ms = []
    fill_ms = []
    pause(SCROLL_INTERVAL_MS)
    for fraction in SCROLL_FRACTIONS:
        start = perf_counter()
        scroll.setValue(round(scroll.maximum() * fraction))
        frame = viewport.grab()
        redraw_ms.append((perf_counter() - start) * 1000)
        fill_ms.append(settle(start, frame, visible_samples()))
        pause(max(0, round(SCROLL_INTERVAL_MS - (perf_counter() - start) * 1000)))

    expected = [f"sample-{row:04}.png 包含工作流" for row in range(COUNT)]
    actual = [" ".join(index.data().split()) for index in indices]
    if actual != expected:
        raise RuntimeError(f"Expected all {COUNT} sorted filenames with 包含工作流; got {len(actual)} results")
    window.close()
    app.processEvents()
    cache_bytes = sum(path.stat().st_size for path in (program_dir / "cache").rglob("*") if path.is_file())
    return {
        "scan_seconds": finished_at - started_at,
        "max_response_gap_ms": max(gaps),
        "median_scroll_redraw_ms": median(redraw_ms),
        "initial_visible_fill_ms": initial_ms,
        "median_scroll_visible_fill_ms": median(fill_ms),
        "scroll_redraw_ms": redraw_ms,
        "scroll_visible_fill_ms": fill_ms,
        "peak_resident_bytes": peak_resident_bytes(),
        "cache_bytes": cache_bytes,
        "workflow_results": len(actual),
        "pyside6": pyside_version,
    }


def benchmark(source, rounds, restart, work_dir):
    git = ["git", "-C", str(source)]
    revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    source_modified = bool(subprocess.check_output(
        [*git, "status", "--porcelain", "--untracked-files=all", "--", "src"], text=True).strip())
    env = {key: value for key, value in os.environ.items() if not key.startswith("QT_")}
    env.update(QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="1", QT_FONT_DPI="96")
    with TemporaryDirectory(prefix="scanner-benchmark-", dir=work_dir) as tmp:
        work = Path(tmp)
        fixture = work / "images"
        create_fixture(fixture)
        results = {"first": []}
        if restart:
            results["restart"] = []
        for number in range(rounds):
            program = work / f"program-{number}"
            program.mkdir()
            for scenario in results:
                print(f"Round {number + 1}/{rounds}: {scenario}", file=sys.stderr, flush=True)
                result = subprocess.check_output([
                    sys.executable, str(Path(__file__).resolve()), "--window",
                    str(source), str(fixture), str(program),
                ], env=env, timeout=300)
                results[scenario].append(json.loads(result))
        summaries = {
            scenario: {key: median(run[key] for run in runs) for key, value in runs[0].items()
                       if isinstance(value, (int, float))}
            for scenario, runs in results.items()
        }
    return {
        "environment": {
            "revision": revision,
            "source_modified": source_modified,
            "os": platform.platform(),
            "cpu": os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor(),
            "logical_cpus": os.cpu_count(),
            "python": platform.python_version(),
            "pillow": pillow_version,
            "qt_platform": env["QT_QPA_PLATFORM"],
            "qt_scale_factor": 1,
            "qt_font_dpi": 96,
            "window": WINDOW_SIZE,
            "thumbnail": THUMBNAIL_SIZE,
            "heartbeat_ms": HEARTBEAT_MS,
            "scroll_interval_ms": SCROLL_INTERVAL_MS,
            "scroll_fractions": SCROLL_FRACTIONS,
        },
        "rounds": results,
        "medians": summaries,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--restart", action="store_true", help="Repeat each scan in a new process with its cache")
    parser.add_argument("--work-dir", type=Path, help="Parent directory for temporary fixtures and caches")
    parser.add_argument("--window", nargs=3, type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be at least 1")
    result = (run_window(*args.window) if args.window
              else benchmark(args.source.resolve(), args.rounds, args.restart, args.work_dir))
    print(json.dumps(result, indent=2))
