import builtins
import json
from os import cpu_count
from threading import Event
from pathlib import Path
from time import monotonic

from PIL import Image, PngImagePlugin

from comfyui_workflow_scanner.scanner import DetectionStatus, inspect_image
from comfyui_workflow_scanner import MainWindow


def png(path: Path, **metadata: str) -> Path:
    info = PngImagePlugin.PngInfo()
    for key, value in metadata.items():
        info.add_text(key, value)
    Image.new("RGB", (2, 2), "white").save(path, pnginfo=info)
    return path


def test_valid_canvas_wins_even_if_prompt_is_invalid(tmp_path):
    path = png(tmp_path / "canvas.png", workflow='{"nodes":[{"type":"KSampler","pos":[0,0],"inputs":[],"outputs":[]}],"links":[]}', prompt='broken')
    result = inspect_image(path)
    assert result.status is DetectionStatus.WORKFLOW
    assert result.diagnostic


def test_valid_prompt_and_plain_prompt_text(tmp_path):
    valid = png(tmp_path / "api.png", prompt='{"1":{"class_type":"KSampler","inputs":{"seed":7}}}')
    plain = png(tmp_path / "plain.png", prompt="a cat")
    assert inspect_image(valid).status is DetectionStatus.PROMPT
    assert inspect_image(plain).status is DetectionStatus.ERROR


def test_missing_fields_is_none_and_bad_canvas_preserves_prompt(tmp_path):
    plain = png(tmp_path / "none.png")
    bad = png(tmp_path / "bad.png", workflow="{}", prompt='{"1":{"class_type":"KSampler","inputs":{}}}')
    assert inspect_image(plain).status is DetectionStatus.NONE
    result = inspect_image(bad)
    assert result.status is DetectionStatus.ERROR
    assert result.prompt


def test_desktop_starts_without_scanning_then_scans_folder(qtbot, tmp_path):
    png(tmp_path / "canvas.png", workflow='{"nodes":[],"links":[]}')
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    assert window.results.count() == 0
    window.scan()
    qtbot.waitUntil(lambda: window.results.count() == 1)
    qtbot.waitUntil(lambda: "扫描完成" in window.summary.text())
    assert "包含工作流: 1" in window.summary.text()


def test_cancel_keeps_completed_results_and_rescan_replaces_old_results(qtbot, tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    png(first / "a.png")
    png(first / "b.png")
    png(second / "new.png", workflow='{"nodes":[],"links":[]}')
    release = Event()
    blocked = Event()
    real_open = builtins.open
    seen = set()

    def slow_open(file, *args, **kwargs):
        if isinstance(file, (str, Path)) and Path(file).parent == first:
            if Path(file) in seen:
                return real_open(file, *args, **kwargs)
            seen.add(Path(file))
            if len(seen) == 2:
                blocked.set()
                release.wait(5)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", slow_open)
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(first))
    window.start_button.click()
    try:
        qtbot.waitUntil(blocked.is_set)
        qtbot.waitUntil(lambda: window.results.model().rowCount() == 1, timeout=1000)
        assert "扫描中" in window.summary.text()
        assert "已处理: 1" in window.summary.text()
        assert "无工作流: 1" in window.summary.text()
        window.results.setCurrentIndex(window.results.model().index(0, 0))
        window.cancel_button.click()
        assert "已取消" in window.summary.text()
        assert window.results.model().rowCount() == 1

        window.directory.setText(str(second))
        window.start_button.click()
        assert not window.results.selectedIndexes()
        assert window.results.model().rowCount() == 0
        qtbot.waitUntil(lambda: "扫描完成" in window.summary.text(), timeout=1000)
    finally:
        release.set()
        qtbot.wait(100)
    assert window.results.model().rowCount() == 1
    assert "已处理: 1" in window.summary.text()
    assert "仅执行数据: 0" in window.summary.text()
    assert "检测失败: 0" in window.summary.text()
    assert "new.png" in window.results.model().index(0, 0).data()
    assert "无工作流: 0" in window.summary.text()
    assert "包含工作流: 1" in window.summary.text()


def test_oversized_metadata_is_rejected(tmp_path):
    path = png(tmp_path / "large.png", workflow=" " * (8 * 1024 * 1024 + 1))
    assert inspect_image(path).status is DetectionStatus.ERROR


def test_canvas_requires_coordinates_and_structured_links(qtbot, tmp_path):
    link = [1, 2, 0, 3, 0, "MODEL"]
    record = dict(id=1, origin_id=2, origin_slot=0, target_id=3, target_slot=0, type="MODEL")
    cases = [
        ([1, 2], [link]), ([1.5, 2], [record]),
        ([], []), ([1], []), ([1, "2"], []), ([True, 2], []),
        ([0, 0], [{}]), ([0, 0], [[]]), ([0, 0], [dict(record, target_slot=None)]),
    ]
    for i, (pos, links) in enumerate(cases):
        nodes = [{"id": key, "type": "Unknown", "pos": pos} for key in (2, 3)]
        png(tmp_path / f"{i}.png", workflow=json.dumps(dict(nodes=nodes, links=links)))
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.start_button.click()
    qtbot.waitUntil(window.start_button.isEnabled)
    assert "检测失败: 7" in window.summary.text()
    window.status_buttons["包含工作流"].click()
    window.results.selectAll()
    assert {r.path.name for r in window.results.selected_results()} == {"0.png", "1.png"}


def test_cancel_keeps_both_completed_files_while_third_is_blocked(qtbot, tmp_path, monkeypatch):
    for i in range(3):
        png(tmp_path / f"{i}.png")
    blocked, release = Event(), Event()
    real_open = builtins.open

    def slow_open(file, *args, **kwargs):
        if isinstance(file, (str, Path)) and Path(file) == tmp_path / "0.png":
            blocked.set()
            release.wait(5)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", slow_open)
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.start_button.click()
    try:
        qtbot.waitUntil(blocked.is_set)
        qtbot.waitUntil(lambda: window.results.count() == 2, timeout=1000)
        window.sort_direction.setCurrentText("降序")
        assert window.results.model().index(0, 0).data().startswith("2.png")
        window.search.setText("1.png")
        window.results.selectAll()
        assert [result.path.name for result in window.results.selected_results()] == ["1.png"]
        window.cancel_button.click()
        assert "已处理: 2" in window.summary.text()
        assert "已取消" in window.summary.text()
    finally:
        release.set()
    qtbot.wait(100)
    window.search.clear()
    assert window.results.count() == 2
    assert window.start_button.isEnabled()


def test_can_close_window_during_blocked_scan(qtbot, tmp_path, monkeypatch):
    path = png(tmp_path / "blocked.png")
    blocked, release = Event(), Event()
    real_open = builtins.open

    def slow_open(file, *args, **kwargs):
        if isinstance(file, (str, Path)) and Path(file) == path:
            blocked.set()
            release.wait(5)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", slow_open)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.directory.setText(str(tmp_path))
    window.start_button.click()
    try:
        qtbot.waitUntil(blocked.is_set)
        start = monotonic()
        assert window.close()
        assert monotonic() - start < 1
        assert not window.isVisible()
    finally:
        release.set()

def test_repeated_cancels_wait_for_capacity_without_losing_the_next_scan(qtbot, tmp_path, monkeypatch):
    from comfyui_workflow_scanner import scan_session

    old = []
    for i in range(min(4, max(2, (cpu_count() or 1) // 2))):
        folder = tmp_path / str(i)
        folder.mkdir()
        old.append(png(folder / "old.png"))
    new_dir = tmp_path / "new"
    new_dir.mkdir()
    new = png(new_dir / "new.png")
    started = {path: Event() for path in [*old, new]}
    release = {path: Event() for path in old}

    def inspect(path):
        started[path].set()
        if path in release:
            release[path].wait(10)
        return inspect_image(path)

    monkeypatch.setattr(scan_session, "inspect_image", inspect)
    window = MainWindow()
    qtbot.addWidget(window)
    try:
        for path in old:
            window.directory.setText(str(path.parent))
            window.start_button.click()
            qtbot.waitUntil(started[path].is_set)
            window.cancel_button.click()
        window.directory.setText(str(new_dir))
        window.start_button.click()
        assert "扫描中" in window.summary.text()
        qtbot.wait(100)
        assert not started[new].is_set()
        release[old[0]].set()
        qtbot.waitUntil(window.start_button.isEnabled)
        assert window.results.count() == 1
        assert "new.png" in window.results.model().index(0, 0).data()
    finally:
        for event in release.values():
            event.set()
