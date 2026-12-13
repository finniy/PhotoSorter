import json
from pathlib import Path

from PyQt6.QtCore import QIODevice, QSaveFile


def save_bytes(path, data):
    file = QSaveFile(str(path))
    if not file.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    if file.write(data) != len(data):
        file.cancelWriting()
        raise OSError(file.errorString())
    if not file.commit():
        raise OSError(file.errorString())


def read_settings(path):
    try:
        values = json.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        return {}
    if not isinstance(values, dict):
        raise ValueError("Неверный формат настроек")
    return values


def save_settings(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    save_bytes(path, json.dumps(values, ensure_ascii=False, indent=2).encode("utf8"))


def saved_folder(value):
    if isinstance(value, str) and "\0" not in value and Path(value).is_absolute():
        return Path(value)
    return None
