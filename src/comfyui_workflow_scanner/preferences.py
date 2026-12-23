import json
import sys
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile


def program_path() -> Path:
    program = sys.executable if getattr(sys, "frozen", False) else sys.argv[0]
    return Path(program)


def settings_path() -> Path:
    return program_path().resolve().with_name("settings.json")


def load_preferences() -> dict:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def save_preferences(settings: dict) -> bool:
    data = json.dumps(settings, ensure_ascii=False).encode()
    file = QSaveFile(str(settings_path()))
    return file.open(QIODevice.WriteOnly) and file.write(data) == len(data) and file.commit()
