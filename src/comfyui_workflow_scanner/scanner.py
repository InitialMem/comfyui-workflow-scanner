from __future__ import annotations

import json
import math
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import cached_property
from os.path import abspath, normcase
from pathlib import Path
from typing import Any, NamedTuple

from PIL import Image


class DetectionStatus(StrEnum):
    WORKFLOW = "包含工作流"
    PROMPT = "仅执行数据"
    NONE = "无工作流"
    ERROR = "检测失败"


class SourceRevision(NamedTuple):
    path: str
    size_bytes: int | None
    mtime_ns: int | None
    file_identity: tuple[int, int, int] | None


@dataclass(frozen=True)
class ScanResult:
    path: Path
    status: DetectionStatus
    diagnostic: str | None = None
    workflow: dict[str, Any] | None = None
    prompt: dict[str, Any] | None = None
    size_bytes: int | None = None
    mtime_ns: int | None = None
    file_identity: tuple[int, int, int] | None = None

    @cached_property
    def revision(self) -> SourceRevision:
        return SourceRevision(normcase(abspath(self.path)), self.size_bytes,
                              self.mtime_ns, self.file_identity)


def _position(pos):
    return (isinstance(pos, list) and len(pos) == 2
            and all(type(v) is int or (type(v) is float and math.isfinite(v)) for v in pos))


def _link(link):
    if isinstance(link, dict):
        fields = ("id", "origin_id", "origin_slot", "target_id", "target_slot", "type")
        link = [link.get(key) for key in fields]
    if not isinstance(link, list) or len(link) != 6:
        return False
    key, source, output, target, slot, kind = link
    return (all(type(v) is int or (isinstance(v, str) and v.strip()) for v in (key, source, target))
            and type(output) is int and type(slot) is int
            and (type(kind) is int or isinstance(kind, (str, list)) and bool(kind)))


def _workflow(value: Any) -> bool:
    return (isinstance(value, dict) and isinstance(value.get("nodes"), list)
            and all(isinstance(node, dict) and isinstance(node.get("type"), str)
                    and _position(node.get("pos"))
                    and isinstance(node.get("inputs", []), list)
                    and isinstance(node.get("outputs", []), list) for node in value["nodes"])
            and isinstance(value.get("links"), list)
            and all(_link(link) for link in value["links"]))


def _prompt(value: Any) -> bool:
    return isinstance(value, dict) and bool(value) and all(
        isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("class_type"), str)
        and isinstance(v.get("inputs"), dict) for k, v in value.items()
    )


def _file_identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_ctime_ns


def require_current(result: ScanResult) -> None:
    message = "源文件已变化或无法访问，请重新扫描"
    try:
        stat = result.path.stat()
    except OSError as exc:
        raise OSError(message) from exc
    if ((stat.st_size, stat.st_mtime_ns) != (result.size_bytes, result.mtime_ns)
            or result.file_identity is not None and _file_identity(stat) != result.file_identity):
        raise OSError(message)


def reread(result: ScanResult) -> ScanResult:
    require_current(result)
    current = inspect_image(result.path)
    require_current(result)
    return current


def inspect_image(path: Path) -> ScanResult:
    try:
        stat = path.stat()
    except OSError as exc:
        return ScanResult(path, DetectionStatus.ERROR, str(exc))
    result = _inspect(path)
    return replace(result, size_bytes=stat.st_size, mtime_ns=stat.st_mtime_ns,
                   file_identity=_file_identity(stat))


def _field(raw, label, valid):
    if raw is None:
        return None, None
    try:
        if not isinstance(raw, str):
            raise ValueError("结构无效")
        if len(raw.encode("utf-8")) > 8 * 1024 * 1024:
            raise ValueError("超过 8 MiB 限制")
        data = json.loads(raw)
        if not valid(data):
            raise ValueError("结构无效")
        return data, None
    except (ValueError, RecursionError) as exc:
        return None, f"{label}字段异常：{exc}"


@contextmanager
def open_image(path: Path):
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("图片文件超过 32 MiB 限制")
    with Image.open(path, formats=("PNG", "JPEG", "WEBP")) as image:
        if image.width * image.height > 100_000_000:
            raise ValueError("图片尺寸超出限制")
        yield image


def _inspect(path: Path) -> ScanResult:
    try:
        with open_image(path) as image:
            image.verify()
        with open_image(path) as image:
            image.load()
            info = image.info.copy()
            if image.format in {"WEBP", "JPEG"}:
                for value in image.getexif().values():
                    if isinstance(value, str):
                        key, separator, data = value.partition(":")
                        if separator and key in {"workflow", "prompt"}:
                            info[key] = data
        canvas, canvas_error = _field(info.get("workflow"), "画布工作流", _workflow)
        prompt, prompt_error = _field(info.get("prompt"), "执行数据", _prompt)
        if canvas is not None:
            return ScanResult(path, DetectionStatus.WORKFLOW, prompt_error, canvas, prompt)
        if canvas_error or prompt_error:
            return ScanResult(path, DetectionStatus.ERROR, canvas_error or prompt_error, prompt=prompt)
        if prompt is not None:
            return ScanResult(path, DetectionStatus.PROMPT, prompt=prompt)
        return ScanResult(path, DetectionStatus.NONE)
    except Exception as exc:
        return ScanResult(path, DetectionStatus.ERROR, str(exc))


FORMATS = {"PNG": {".png"}, "JPG/JPEG": {".jpg", ".jpeg"}, "WebP": {".webp"}}


@dataclass
class Traversal:
    has_entries: bool = False
    inaccessible: Path | None = None

    def feedback(self, matched: bool) -> str:
        if self.inaccessible:
            return f"无法访问：{self.inaccessible}"
        if matched:
            return ""
        return "没有匹配的图片" if self.has_entries else "目录为空"


def image_paths(directory: Path, extensions: set[str], recursive: bool, traversal: Traversal):
    pending = [directory.absolute()]
    while pending:
        folder = pending.pop()
        try:
            entries = list(folder.iterdir())
        except OSError:
            traversal.inaccessible = folder
            continue
        for path in entries:
            traversal.has_entries = True
            try:
                if path.is_symlink() or path.is_junction():
                    continue
                if path.is_dir():
                    if recursive:
                        pending.append(path)
                elif path.suffix.casefold() in extensions and path.is_file():
                    yield path
            except OSError:
                traversal.inaccessible = path
