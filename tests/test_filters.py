import pytest
from PIL import Image, PngImagePlugin

from comfyui_workflow_scanner import MainWindow


@pytest.fixture
def window(qtbot, tmp_path):
    for name, key, data in (
        ("Art.png", "workflow", '{"nodes":[],"links":[]}'),
        ("star.png", "prompt", '{"1":{"class_type":"KSampler","inputs":{}}}'),
        ("art2.png", "comment", "plain"),
    ):
        info = PngImagePlugin.PngInfo()
        info.add_text(key, data)
        Image.new("RGB", (8, 8)).save(tmp_path / name, pnginfo=info)
    (tmp_path / "bad.png").write_bytes(b"broken")
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.show()
    window.start_button.click()
    qtbot.waitUntil(window.start_button.isEnabled)
    return window


def filenames(window):
    gallery = window.results
    return [gallery.model().index(row, 0).data().split("　")[0]
            for row in range(gallery.count())]


def test_status_and_filename_filter_remove_hidden_selections(qtbot, window):
    assert set(filenames(window)) == {"Art.png", "star.png", "art2.png", "bad.png"}
    window.results.selectAll()
    qtbot.keyClicks(window.search, "art")
    assert set(filenames(window)) == {"Art.png", "art2.png"}
    assert window.selection_count.text() == "已选 2 张"
    window.status_buttons["包含工作流"].click()
    assert filenames(window) == ["Art.png"]
    assert window.selection_count.text() == "已选 1 张"
    assert "Art.png" in window.details.properties.text()
    window.status_buttons["仅执行数据"].click()
    assert "Art.png" not in window.details.properties.text()
    assert not filenames(window)
    assert window.no_matches.isVisible() and "没有匹配" in window.no_matches.text()
    window.search.clear()
    assert not window.no_matches.isVisible()
    assert filenames(window) == ["star.png"]
    window.status_buttons["检测失败"].click()
    assert filenames(window) == ["bad.png"]
    window.status_buttons["无工作流"].click()
    assert filenames(window) == ["art2.png"]
    window.status_buttons["全部"].click()
    assert len(filenames(window)) == 4
    assert window.selection_count.text() == "已选 0 张"


def test_order_by_name_mtime_and_size_survives_rescan(qtbot, tmp_path):
    import os

    for name, timestamp, length in (("a", 300, 100), ("b", 100, 300), ("c", 200, 200)):
        path = tmp_path / f"{name}.png"
        info = PngImagePlugin.PngInfo()
        info.add_text("comment", "x" * length)
        Image.new("RGB", (8, 8)).save(path, pnginfo=info)
        os.utime(path, (timestamp, timestamp))
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.show()
    window.start_button.click()
    qtbot.waitUntil(window.start_button.isEnabled)
    for key, sequence in (("文件名", "abc"), ("修改时间", "bca"), ("文件大小", "acb")):
        window.sort_field.setCurrentText(key)
        for direction, expected in (("升序", sequence), ("降序", sequence[::-1])):
            window.sort_direction.setCurrentText(direction)
            assert filenames(window) == [f"{letter}.png" for letter in expected]

    window.status_buttons["无工作流"].click()
    window.search.setText(".png")
    window.results.selectAll()

    def rename_when_preview_releases_file():
        try:
            (tmp_path / "c.png").rename(tmp_path / "c.jpg")
        except PermissionError as exc:
            if getattr(exc, "winerror", None) != 32:
                raise
            return False
        return True

    qtbot.waitUntil(rename_when_preview_releases_file)
    (tmp_path / "bad.png").write_bytes(b"broken")
    window.start_button.click()
    assert not filenames(window)
    qtbot.waitUntil(window.start_button.isEnabled)
    assert filenames(window) == ["b.png", "a.png"]
    assert window.selection_count.text() == "已选 0 张"
