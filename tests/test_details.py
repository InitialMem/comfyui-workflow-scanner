import builtins
import json
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import pytest
from PIL import Image, PngImagePlugin
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QWheelEvent
from PySide6.QtWidgets import QApplication

from comfyui_workflow_scanner import MainWindow
from comfyui_workflow_scanner import details as details_module


def scan(qtbot, path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(path))
    window.show()
    window.start_button.click()
    qtbot.waitUntil(lambda: "扫描完成" in window.summary.text())
    return window


def click(qtbot, gallery, name, double=False):
    for row in range(gallery.count()):
        index = gallery.model().index(row, 0)
        if index.data().startswith(name):
            gallery.scrollTo(index)
            pos = gallery.visualRect(index).center()
            qtbot.mouseClick(gallery.viewport(), Qt.LeftButton, pos=pos)
            if double:
                qtbot.mouseDClick(gallery.viewport(), Qt.LeftButton, pos=pos)
            return
    raise AssertionError(name)


def wait_for_details(qtbot, details):
    qtbot.waitUntil(lambda: "正在加载预览" not in details.properties.text())


def test_click_shows_image_properties_and_both_json_documents(qtbot, tmp_path):
    info = PngImagePlugin.PngInfo()
    canvas = '{"nodes":[],"links":[],"extra":"测试"}'
    api = '{"1":{"class_type":"Unknown","inputs":{}}}'
    info.add_itxt("workflow", canvas)
    info.add_text("prompt", api)
    source = tmp_path / "wide.png"
    Image.new("RGB", (640, 320), "blue").save(source, pnginfo=info)
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, source.name)
    details = window.details
    wait_for_details(qtbot, details)
    assert details.isVisible()
    for value in (str(source), "640 × 320", f"{source.stat().st_size} 字节", "包含工作流"):
        assert value in details.properties.text()
    assert details.image.pixmap().toImage().pixelColor(5, 5) == QColor("blue")
    assert json.loads(details.workflow.toPlainText()) == json.loads(canvas)
    details.tabs.setCurrentWidget(details.prompt)
    assert details.prompt.isVisible()
    assert json.loads(details.prompt.toPlainText()) == json.loads(api)


def test_double_click_and_switch_to_damaged_and_missing_sources(qtbot, tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("workflow", "{")
    info.add_text("prompt", '{"1":{"class_type":"Unknown","inputs":{}}}')
    path = tmp_path / "partial.png"
    Image.new("RGB", (640, 320), "red").save(path, pnginfo=info)
    (tmp_path / "broken.png").write_bytes(b"broken")
    window = scan(qtbot, tmp_path)
    details = window.details
    click(qtbot, window.results, path.name, double=True)
    wait_for_details(qtbot, details)
    assert details.preview.isVisible()
    assert details.large.pixmap().width() > details.image.pixmap().width()
    assert details.large.pixmap().toImage().pixelColor(5, 5) == QColor("red")
    details.preview.close()
    assert "画布工作流" in details.properties.text()
    assert "检测失败" in details.properties.text()
    assert details.prompt.isVisible() and "Unknown" in details.prompt.toPlainText()
    click(qtbot, window.results, "broken.png", double=True)
    wait_for_details(qtbot, details)
    assert not details.preview.isVisible()
    assert "检测失败" in details.properties.text()
    assert details.image.pixmap().isNull()
    assert not details.prompt.toPlainText()
    path.unlink()
    click(qtbot, window.results, path.name, double=True)
    wait_for_details(qtbot, details)
    assert not details.preview.isVisible()
    assert "重新扫描" in details.properties.text()
    assert "上次扫描" in details.properties.text()
    assert "Unknown" in details.prompt.toPlainText()


def test_changed_source_requires_rescan_and_rescan_clears_details(qtbot, tmp_path):
    source = tmp_path / "same.png"
    Image.new("RGB", (640, 320), "red").save(source)
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, source.name)
    Image.new("RGB", (30, 80), "blue").save(source)
    click(qtbot, window.results, source.name, double=True)
    wait_for_details(qtbot, window.details)
    assert "重新扫描" in window.details.properties.text()
    assert not window.details.preview.isVisible()
    assert window.details.image.pixmap().isNull()
    window.start_button.click()
    assert str(source) not in window.details.properties.text()
    qtbot.waitUntil(lambda: "扫描完成" in window.summary.text())
    click(qtbot, window.results, source.name)
    wait_for_details(qtbot, window.details)
    assert "30 × 80" in window.details.properties.text()


def test_keyboard_selection_moves_details_with_gallery(qtbot, tmp_path):
    for name in ("one.png", "two.png"):
        Image.new("RGB", (32, 32)).save(tmp_path / name)
    window = scan(qtbot, tmp_path)
    gallery = window.results
    first, second = [gallery.model().index(i, 0).data().split()[0] for i in range(2)]
    click(qtbot, gallery, first)
    qtbot.keyClick(gallery, Qt.Key_Right)
    assert second in window.details.properties.text()


def test_keyboard_selection_replaces_a_slow_preview_and_its_metadata(qtbot, tmp_path, monkeypatch):
    for name, color, size, steps in (
        ("a-slow.png", "red", (640, 400), 12),
        ("b-fast.png", "blue", (320, 160), 24),
    ):
        info = PngImagePlugin.PngInfo()
        info.add_text("workflow", json.dumps({"nodes": [], "links": [], "name": name}))
        info.add_text("prompt", json.dumps({"1": {"class_type": "KSampler", "inputs": {"steps": steps}}}))
        Image.new("RGB", size, color).save(tmp_path / name, pnginfo=info)
    window = scan(qtbot, tmp_path)
    started, release, returned = Event(), Event(), Event()
    open_image = details_module.open_image

    def slow_open(path):
        if path.name == "a-slow.png":
            started.set()
            release.wait(timeout=2)
            returned.set()
        return open_image(path)

    monkeypatch.setattr(details_module, "open_image", slow_open)
    try:
        click(qtbot, window.results, "a-slow.png")
        qtbot.waitUntil(started.is_set)
        assert not returned.is_set(), "Slow image opening blocked gallery input"
        qtbot.keyClick(window.results, Qt.Key_Right)
        details = window.details
        qtbot.waitUntil(lambda: "320 × 160" in details.properties.text())
        assert not returned.is_set()
        assert str(tmp_path / "b-fast.png") in details.properties.text()
        assert details.image.pixmap().toImage().pixelColor(5, 5) == QColor("blue")
        assert "Steps：24" in details.parameters.toPlainText()
        assert json.loads(details.workflow.toPlainText())["name"] == "b-fast.png"
        assert json.loads(details.prompt.toPlainText())["1"]["inputs"]["steps"] == 24
    finally:
        release.set()
    qtbot.waitUntil(returned.is_set)
    qtbot.wait(100)
    assert str(tmp_path / "b-fast.png") in details.properties.text()


@pytest.mark.parametrize("action", ["dismiss", "clear", "rescan", "close", "replace"])
def test_delayed_large_preview_respects_later_actions(qtbot, tmp_path, monkeypatch, action):
    source = tmp_path / "slow.png"
    Image.new("RGB", (640, 400), "red").save(source)
    window = scan(qtbot, tmp_path)
    details = window.details
    opened, release, decoded = Event(), Event(), Event()
    real_open_image = details_module.open_image

    @contextmanager
    def delayed_preview(path):
        with real_open_image(path) as image:
            snapshot = image.copy()
        opened.set()
        release.wait(timeout=2)
        with snapshot:
            yield snapshot
        decoded.set()

    monkeypatch.setattr(details_module, "open_image", delayed_preview)
    try:
        click(qtbot, window.results, source.name, double=True)
        qtbot.waitUntil(opened.is_set)
        assert not decoded.is_set()
        assert details.preview.isVisible() and details.large.pixmap().isNull()
        screen_center = window.screen().availableGeometry().center()
        assert (details.preview.frameGeometry().center() - screen_center).manhattanLength() <= 2
        if action == "dismiss":
            qtbot.keyClick(details.preview, Qt.Key_Escape)
        elif action == "clear":
            window.results.clearSelection()
        elif action == "rescan":
            window.start_button.click()
        elif action == "close":
            window.close()
        else:
            Image.new("RGB", (32, 32), "blue").save(source)
    finally:
        release.set()
    qtbot.waitUntil(decoded.is_set)
    if action == "dismiss":
        wait_for_details(qtbot, details)
        assert not details.image.pixmap().isNull()
    elif action == "replace":
        wait_for_details(qtbot, details)
        assert "重新扫描" in details.properties.text()
        assert details.image.pixmap().isNull()
    else:
        qtbot.wait(100)
        assert details.properties.text() == "选择图片查看详情"
        assert details.image.pixmap().isNull()
    assert not details.preview.isVisible()
    assert details.large.pixmap().isNull()


def test_large_preview_fits_screen_after_exif_rotation(qtbot, tmp_path):
    source = tmp_path / "turned.jpg"
    image = Image.new("RGB", (1600, 1200), "red")
    image.paste("blue", (800, 0, 1600, 1200))
    exif = image.getexif()
    exif[274] = 6
    image.save(source, exif=exif)
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, source.name, double=True)
    details = window.details
    wait_for_details(qtbot, details)
    assert "1200 × 1600" in details.properties.text()
    assert details.preview.isVisible()
    preview = details.large.pixmap().toImage()
    available = details.preview.screen().availableSize()
    assert details.preview.width() <= available.width()
    assert details.preview.height() <= available.height()
    assert preview.width() / preview.height() == pytest.approx(0.75, abs=.01)
    assert preview.pixelColor(5, 5).red() > 240
    assert preview.pixelColor(5, preview.height() - 5).blue() > 240
    assert details.image.pixmap().height() == 180


@pytest.mark.parametrize("portrait", [False, True], ids=["wide", "tall"])
def test_large_preview_displays_single_pixel_thin_images(qtbot, tmp_path, portrait):
    source = tmp_path / "thin.png"
    longest_screen_edge = max(
        max(screen.size().width(), screen.size().height()) for screen in QApplication.screens()
    )
    long_edge = longest_screen_edge * 3
    size = (1, long_edge) if portrait else (long_edge, 1)
    Image.new("RGB", size, "red").save(source)
    window = scan(qtbot, tmp_path)

    click(qtbot, window.results, source.name, double=True)
    details = window.details
    wait_for_details(qtbot, details)

    assert details.preview.isVisible()
    viewport = details.large.contentsRect()
    assert viewport.width() > 0 and viewport.height() > 0
    rendered = details.large.grab().toImage()
    center = rendered.rect().center()
    cross_section = (
        (rendered.pixelColor(x, center.y()) for x in range(rendered.width())) if portrait else
        (rendered.pixelColor(center.x(), y) for y in range(rendered.height()))
    )
    assert any(color.red() > color.green() for color in cross_section)


def test_large_preview_centers_zooms_pans_and_resets(qtbot, tmp_path):
    source = tmp_path / "preview.png"
    image = Image.new("RGB", (400, 100), "red")
    image.paste("blue", (120, 0, 140, 100))
    image.save(source)
    window = scan(qtbot, tmp_path)
    preview, view = window.details.preview, window.details.large

    click(qtbot, window.results, source.name, double=True)
    wait_for_details(qtbot, window.details)
    screen_center = window.screen().availableGeometry().center()
    assert (preview.frameGeometry().center() - screen_center).manhattanLength() <= 2
    preview.resize(preview.width(), preview.height() + 100)
    initial = view.image_rect(view.pixmap())
    assert initial.width() == 400
    assert initial.height() == 100
    assert initial.center() == QPointF(view.width() / 2, view.height() / 2)
    anchor = QPoint(130, view.height() // 2)

    def displayed_color(position):
        rendered = view.grab()
        return rendered.toImage().pixelColor(position * rendered.devicePixelRatio())

    def scroll(delta):
        wheel = QWheelEvent(
            QPointF(anchor), QPointF(view.mapToGlobal(anchor)), QPoint(), QPoint(0, delta),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
        )
        QApplication.sendEvent(view, wheel)
        return view.image_rect(view.pixmap())

    enlarged = scroll(120)
    assert enlarged.width() == pytest.approx(initial.width() * 1.2)
    assert (anchor.x() - enlarged.x()) / enlarged.width() == pytest.approx(
        (anchor.x() - initial.x()) / initial.width()
    )
    assert enlarged.center().y() == initial.center().y()
    assert displayed_color(anchor) == QColor("blue")
    qtbot.mousePress(view, Qt.LeftButton, pos=anchor)
    destination = anchor + QPoint(-25, 12)
    qtbot.mouseMove(view, pos=destination)
    qtbot.mouseRelease(view, Qt.LeftButton, pos=destination)
    panned = view.image_rect(view.pixmap())
    assert panned.center().x() == pytest.approx(enlarged.center().x() - 25)
    assert panned.center().y() == enlarged.center().y()
    assert displayed_color(anchor) == QColor("red")
    assert displayed_color(anchor - QPoint(25, 0)) == QColor("blue")
    assert scroll(-120) == initial
    assert scroll(-120).width() < initial.width()

    preview.close()
    click(qtbot, window.results, source.name, double=True)
    wait_for_details(qtbot, window.details)
    assert (preview.frameGeometry().center() - screen_center).manhattanLength() <= 2
    reopened = view.image_rect(view.pixmap())
    assert reopened.size() == initial.size()
    assert reopened.center() == QPointF(view.width() / 2, view.height() / 2)


@pytest.mark.parametrize("failure", ["decode", "delete", "replace"])
def test_preview_failure_keeps_scanned_metadata(qtbot, tmp_path, monkeypatch, failure):
    info = PngImagePlugin.PngInfo()
    workflow = {"nodes": [], "links": []}
    prompt = {"1": {"class_type": "KSampler", "inputs": {"steps": 17}}}
    info.add_text("workflow", json.dumps(workflow))
    info.add_text("prompt", json.dumps(prompt))
    source = tmp_path / "metadata.png"
    Image.new("RGB", (10, 10)).save(source, pnginfo=info)
    window = scan(qtbot, tmp_path)

    def unreadable_preview(_):
        raise OSError("image decoder failed")

    if failure == "decode":
        monkeypatch.setattr(details_module, "open_image", unreadable_preview)
    elif failure == "delete":
        source.unlink()
    else:
        source.write_bytes(b"invalid replacement")
    click(qtbot, window.results, source.name, double=True)
    details = window.details
    wait_for_details(qtbot, details)
    assert "预览失败" in details.properties.text()
    assert not details.preview.isVisible()
    assert details.image.pixmap().isNull()
    assert "上次扫描" in details.properties.text()
    assert "Steps：17" in details.parameters.toPlainText()
    assert json.loads(details.workflow.toPlainText()) == workflow
    assert json.loads(details.prompt.toPlainText()) == prompt


def save_prompt(path, prompt):
    info = PngImagePlugin.PngInfo()
    info.add_itxt("prompt", json.dumps(prompt))
    Image.new("RGB", (32, 32)).save(path, pnginfo=info)


def test_details_show_parameters_from_connected_nodes(qtbot, tmp_path):
    save_prompt(tmp_path / "known.png", {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "base.safetensors"}},
        "2": {"class_type": "LoraLoader", "inputs": {"model": ["1", 0], "lora_name": "ink.safetensors"}},
        "6": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["2", 0], "lora_name": "blue"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "山水"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "blur"}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["6", 0], "positive": ["3", 0], "negative": ["4", 0],
            "seed": 0, "steps": 20, "cfg": 6.5, "sampler_name": "euler",
        }},
    })
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, "known.png")
    wait_for_details(qtbot, window.details)
    view = window.details.parameters
    assert view.isVisible() and view.isReadOnly()
    assert view.toPlainText().splitlines() == [
        "KSampler #5", "正向提示词：山水", "负向提示词：blur", "模型：base.safetensors",
        "LoRA：ink.safetensors、blue", "Seed：0", "Steps：20", "CFG：6.5", "采样器：euler",
    ]


def test_sampler_groups_and_unknown_nodes_stay_separate(qtbot, tmp_path):
    custom = {"1": {"class_type": "Custom", "inputs": {"text": "unknown"}}}
    save_prompt(tmp_path / "custom.png", custom)
    save_prompt(tmp_path / "multi.png", {
        **custom,
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "night"}},
        "3": {"class_type": "KSampler", "inputs": {"positive": ["2", 0], "steps": 12}},
        "4": {"class_type": "KSamplerAdvanced", "inputs": {
            "negative": ["2", 0], "positive": ["1", 0], "noise_seed": 19,
            "steps": ["1", 0], "sampler_name": "dpmpp_2m",
        }},
    })
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, "multi.png")
    details = window.details
    wait_for_details(qtbot, details)
    assert details.parameters.toPlainText().splitlines() == [
        "KSampler #3", "正向提示词：night", "负向提示词：", "模型：", "LoRA：",
        "Seed：", "Steps：12", "CFG：", "采样器：", "",
        "KSamplerAdvanced #4", "正向提示词：", "负向提示词：night", "模型：", "LoRA：",
        "Seed：19", "Steps：", "CFG：", "采样器：dpmpp_2m",
    ]
    click(qtbot, window.results, "custom.png")
    wait_for_details(qtbot, details)
    assert not details.parameters.toPlainText()
    assert details.prompt.isVisible()
    assert json.loads(details.prompt.toPlainText()) == custom


def test_cycle_in_lora_chain_leaves_model_and_loras_blank(qtbot, tmp_path):
    save_prompt(tmp_path / "cycle.png", {
        "1": {"class_type": "LoraLoader", "inputs": {"model": ["2", 0], "lora_name": "ink"}},
        "2": {"class_type": "LoraLoader", "inputs": {"model": ["1", 0], "lora_name": "blue"}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["2", 0]}},
    })
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, "cycle.png")
    wait_for_details(qtbot, window.details)
    assert window.details.parameters.toPlainText().splitlines()[3:5] == ["模型：", "LoRA："]


def test_damaged_field_keeps_other_json_available(qtbot, tmp_path):
    canvas = '{"nodes":[],"links":[]}'
    api = '{"1":{"class_type":"Unknown","inputs":{}}}'
    for i, bad in enumerate((" " * (8 * 1024 * 1024 + 1), "1" * 4301, "[" * 3000)):
        for name, workflow, prompt in (("canvas", canvas, bad), ("api", bad, api)):
            info = PngImagePlugin.PngInfo()
            info.add_text("workflow", workflow)
            info.add_text("prompt", prompt)
            Image.new("RGB", (2, 2)).save(tmp_path / f"{name}{i}.png", pnginfo=info)
    window = scan(qtbot, tmp_path)
    assert "包含工作流: 3" in window.summary.text()
    assert "检测失败: 3" in window.summary.text()
    for i in range(3):
        click(qtbot, window.results, f"canvas{i}.png")
        wait_for_details(qtbot, window.details)
        assert "执行数据字段异常" in window.details.properties.text()
        assert json.loads(window.details.workflow.toPlainText()) == json.loads(canvas)
        click(qtbot, window.results, f"api{i}.png")
        wait_for_details(qtbot, window.details)
        assert "画布工作流字段异常" in window.details.properties.text()
        assert json.loads(window.details.prompt.toPlainText()) == json.loads(api)


def test_oversized_image_is_never_opened_for_scan_or_preview(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "large.png"
    Image.new("RGB", (2, 2)).save(path)
    with path.open("ab") as stream:
        stream.truncate(32 * 1024 * 1024 + 1)
    opened = []
    real_open = builtins.open

    def track_open(file, *args, **kwargs):
        if isinstance(file, (str, Path)) and Path(file) == path:
            opened.append(file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", track_open)
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, path.name, double=True)
    wait_for_details(qtbot, window.details)
    assert "32 MiB" in window.details.properties.text()
    assert not opened
    assert window.details.image.pixmap().isNull()
    assert not window.details.preview.isVisible()


def test_reclick_verifies_source_without_clearing_image_or_changing_tab(qtbot, tmp_path, monkeypatch):
    source = tmp_path / "image.png"
    info = PngImagePlugin.PngInfo()
    info.add_text("workflow", '{"nodes":[],"links":[]}')
    info.add_text("prompt", '{"1":{"class_type":"Unknown","inputs":{}}}')
    Image.new("RGB", (40, 40), "red").save(source, pnginfo=info)
    window = scan(qtbot, tmp_path)
    click(qtbot, window.results, source.name)
    details = window.details
    wait_for_details(qtbot, details)
    details.tabs.setCurrentWidget(details.prompt)

    started, release = Event(), Event()
    verify = details_module.require_current

    def verify_slowly(result):
        started.set()
        release.wait(5)
        verify(result)

    monkeypatch.setattr(details_module, "require_current", verify_slowly)
    try:
        click(qtbot, window.results, source.name)
        qtbot.waitUntil(started.is_set)
        assert details.tabs.currentWidget() is details.prompt
        assert details.image.pixmap().toImage().pixelColor(5, 5) == QColor("red")
    finally:
        release.set()
    qtbot.wait(100)
    assert details.tabs.currentWidget() is details.prompt
    source.unlink()
    click(qtbot, window.results, source.name)
    qtbot.waitUntil(lambda: "重新扫描" in details.properties.text())
    assert details.image.pixmap().isNull()
    assert details.tabs.currentWidget() is details.prompt
