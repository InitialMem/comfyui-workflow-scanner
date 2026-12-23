import json
from contextlib import contextmanager
from itertools import count
from pathlib import Path
from shutil import copyfileobj

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from .scanner import reread


@contextmanager
def exclusive_output(directory: Path, stem: str, suffix: str):
    for number in count(1):
        tag = "" if number == 1 else f" ({number})"
        path = directory / f"{stem}{tag}{suffix}"
        try:
            stream = path.open("xb")
        except FileExistsError:
            continue
        with stream:
            yield stream
        return


def show_report(parent, title: str, succeeded: int, skipped: list[str], failed: list[str]):
    report = QMessageBox(parent)
    report.setAttribute(Qt.WA_DeleteOnClose)
    report.setWindowTitle(title)
    report.setText(f"成功 {succeeded}，跳过 {len(skipped)}，失败 {len(failed)}")
    if skipped or failed:
        lines = [f"跳过：{reason}" for reason in skipped]
        lines.extend(f"失败：{reason}" for reason in failed)
        report.setDetailedText("\n".join(lines))
    report.open()


def export_json(selection, directory: Path, *, api: bool):
    label, suffix = ("执行数据", ".api.json") if api else ("画布工作流", ".json")
    succeeded = 0
    skipped, failed = [], []
    for result in selection:
        path = result.path
        try:
            current = reread(result)
        except OSError as error:
            failed.append(f"{path}：{error}")
            continue
        data = current.prompt if api else current.workflow
        if data is None:
            skipped.append(f"{path}：没有可用的{label}")
            continue
        try:
            payload = json.dumps(data, indent=2, allow_nan=False).encode("utf-8")
            with exclusive_output(directory, path.stem, suffix) as target:
                target.write(payload)
            succeeded += 1
        except (OSError, ValueError, RecursionError) as error:
            failed.append(f"{path}：无法写入 JSON，{error}")
    return succeeded, skipped, failed


def copy_images(selection, directory: Path):
    failed = []
    for result in selection:
        path = result.path
        try:
            with path.open("rb") as source:
                with exclusive_output(directory, path.stem, path.suffix) as target:
                    copyfileobj(source, target)
        except OSError as error:
            reason = "无法读取原图" if error.filename == str(path) else "无法写入目标或完成复制"
            failed.append(f"{path}：{reason}（{error.strerror}）")
    return len(selection) - len(failed), [], failed
