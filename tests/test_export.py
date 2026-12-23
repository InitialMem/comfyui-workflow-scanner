import json

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo


CANVAS = {"nodes": [{"type": "Custom", "pos": [2, 4]}], "links": [], "extra": {"未知": True}}
API = {"7": {"class_type": "Custom", "inputs": {"seed": 123}, "other": ["红", None]}}


@pytest.fixture
def window(tmp_path, scan_selection):
    for name, fields in {
        "图.01": {"workflow": CANVAS, "prompt": API},
        "api": {"prompt": API},
        "plain": {},
        "broken": {"workflow": {}, "prompt": API},
    }.items():
        info = PngInfo()
        for key, value in fields.items():
            info.add_text(key, json.dumps(value))
        Image.new("RGB", (8, 8)).save(tmp_path / f"{name}.png", pnginfo=info)
    return scan_selection()


def test_canvas_export_skips_missing_workflows(window, output_report, tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    existing = target / "图.01.json"
    existing.write_bytes(b"keep")
    report = output_report(window, window.export_workflow_button)
    assert report.text() == "成功 1，跳过 3，失败 0"
    for name in ("api.png", "broken.png", "plain.png"):
        assert name in report.detailedText()
    assert existing.read_bytes() == b"keep"
    assert json.loads((target / "图.01 (2).json").read_bytes()) == CANVAS
    assert len(list(target.iterdir())) == 2


def test_api_export_preserves_valid_prompt_even_with_bad_canvas(window, output_report, tmp_path):
    originals = {p: p.read_bytes() for p in tmp_path.glob("*.png")}
    target = tmp_path / "out"
    target.mkdir()
    existing = target / "图.01.api.json"
    existing.write_bytes(b"keep")
    report = output_report(window, window.export_prompt_button)
    assert report.text() == "成功 3，跳过 1，失败 0"
    assert "plain.png" in report.detailedText()
    assert existing.read_bytes() == b"keep"
    for stem in ("图.01 (2)", "api", "broken"):
        assert json.loads((target / f"{stem}.api.json").read_bytes()) == API
    assert len(list(target.iterdir())) == 4
    for path, data in originals.items():
        assert path.read_bytes() == data


def test_stale_sources_require_rescan_and_other_exports_continue(window, output_report, tmp_path):
    (tmp_path / "api.png").unlink()
    (tmp_path / "broken.png").write_bytes(b"replaced")
    target = tmp_path / "out"
    target.mkdir()
    report = output_report(window, window.export_prompt_button)
    assert report.text() == "成功 1，跳过 1，失败 2"
    assert report.detailedText().count("重新扫描") == 2
    assert list(target.iterdir()) == [target / "图.01.api.json"]


def test_single_export_reports_unwritable_destination(window, output_report, tmp_path):
    window.search.setText("图.01")
    target = tmp_path / "out"
    target.write_bytes(b"keep")
    source = tmp_path / "图.01.png"
    original = source.read_bytes()
    report = output_report(window, window.export_workflow_button)
    assert report.text() == "成功 0，跳过 0，失败 1"
    assert str(source) in report.detailedText()
    assert "无法写入" in report.detailedText()
    assert source.read_bytes() == original
    assert target.read_bytes() == b"keep"
