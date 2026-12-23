import pytest
from PIL import Image


@pytest.fixture
def window(tmp_path, scan_selection):
    for color in ("red", "blue"):
        folder = tmp_path / color
        folder.mkdir()
        Image.new("RGB", (8, 8), color).save(folder / "图.01.PNG")
    Image.new("RGB", (8, 8)).save(tmp_path / "hidden.png")
    window = scan_selection()
    window.search.setText(".01")
    return window


def test_copy_preserves_originals_and_existing_destination(window, tmp_path, output_report):
    originals = {p: p.read_bytes() for p in tmp_path.glob("*/*.PNG")}
    target = tmp_path / "out"
    target.mkdir()
    existing = target / "图.01.PNG"
    existing.write_bytes(b"keep")
    report = output_report(window, window.copy_images_button)
    assert report.text() == "成功 2，跳过 0，失败 0"
    assert existing.read_bytes() == b"keep"
    assert not (target / "hidden.png").exists()
    assert {(target / f"图.01 ({n}).PNG").read_bytes() for n in (2, 3)} == set(originals.values())
    for path, data in originals.items():
        assert path.read_bytes() == data


def test_missing_source_is_reported_and_copy_continues(window, tmp_path, output_report):
    missing = window.results.selected_results()[0].path
    missing.unlink()
    remaining = next(tmp_path.glob("*/*.PNG"))
    target = tmp_path / "out"
    target.mkdir()
    report = output_report(window, window.copy_images_button)
    assert report.text() == "成功 1，跳过 0，失败 1"
    assert str(missing) in report.detailedText()
    assert "无法读取" in report.detailedText()
    assert (target / remaining.name).read_bytes() == remaining.read_bytes()


def test_unwritable_destination_reports_each_failed_copy(window, tmp_path, output_report):
    originals = {p: p.read_bytes() for p in tmp_path.glob("*/*.PNG")}
    target = tmp_path / "out"
    target.write_bytes(b"directory replaced by file")
    report = output_report(window, window.copy_images_button)
    assert report.text() == "成功 0，跳过 0，失败 2"
    assert "无法写入" in report.detailedText()
    for path, data in originals.items():
        assert str(path) in report.detailedText()
        assert path.read_bytes() == data
    assert target.read_bytes() == b"directory replaced by file"
