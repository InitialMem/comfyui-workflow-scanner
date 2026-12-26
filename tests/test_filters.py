import json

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


def test_search_generation_parameters_in_scanned_gallery(qtbot, tmp_path):
    canvas = {"nodes": [], "links": [], "name": "Night Trail"}
    prompt = {
        "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "A Night Trail in snow"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "Soft Focus"}},
        "3": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "BaseXL.safetensors"}},
        "4": {"class_type": "LoraLoader", "inputs": {"lora_name": "Silver", "model": ["3", 0]}},
        "5": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "Grain", "model": ["4", 0]}},
        "6": {"class_type": "KSampler", "inputs": {
            "positive": ["1", 0], "negative": ["2", 0], "model": ["5", 0],
            "seed": 91234, "steps": 47, "cfg": 6.75, "sampler_name": "euler_ancestral",
        }},
        "7": {"class_type": "KSamplerAdvanced", "inputs": {"noise_seed": 89012}},
    }
    for name, metadata in (
        ("001.png", {"prompt": prompt, "workflow": canvas}),
        ("002.png", {"prompt": {
            "1": prompt["1"], "2": {"class_type": "KSampler", "inputs": {"positive": ["1", 0]}},
        }}),
        ("canvas.png", {"workflow": canvas}),
        ("night.png", {}),
        ("unknown.png", {"prompt": {"1": {"class_type": "Custom", "inputs": {"text": "Night Trail"}}}}),
    ):
        info = PngImagePlugin.PngInfo()
        for key, value in metadata.items():
            info.add_text(key, json.dumps(value))
        Image.new("RGB", (8, 8)).save(tmp_path / name, pnginfo=info)

    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.show()
    window.start_button.click()
    qtbot.waitUntil(window.start_button.isEnabled)

    window.search.setText("NIGHT")
    assert filenames(window) == ["night.png"]
    window.search_mode.setCurrentText("生成参数")
    assert filenames(window) == ["001.png", "002.png"]
    for query in ("sOfT fOcUs", "basexl", "silver", "grain", "123", "47", "6.75", "ANCESTRAL", "890"):
        window.search.setText(query)
        assert filenames(window) == ["001.png"], query
    for query in ("KSampler", "Seed", "Silver、Grain", "Night snow"):
        window.search.setText(query)
        assert not filenames(window), query

    window.search.setText("nIGHT tRAIL")
    window.sort_direction.setCurrentText("降序")
    assert filenames(window) == ["002.png", "001.png"]
    window.results.selectAll()
    window.status_buttons["包含工作流"].click()
    assert filenames(window) == ["001.png"]
    assert window.selection_count.text() == "已选 1 张"
    window.search.clear()
    assert filenames(window) == ["canvas.png", "001.png"]
    assert window.selection_count.text() == "已选 1 张"
    window.status_buttons["全部"].click()
    assert filenames(window) == ["unknown.png", "night.png", "canvas.png", "002.png", "001.png"]
    window.search.setText("NIGHT")
    window.search_mode.setCurrentText("文件名")
    assert filenames(window) == ["night.png"]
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
