from collections import defaultdict
import ctypes
import hashlib
import json
from pathlib import Path
import stat
import shutil
from uuid import uuid4

from photosorter.recognition.duplicates import digest, signature
from .sorter import OUTPUT, linked
from .library import PEOPLE
from .media_formats import SUPPORTED, jpeg_bytes
from PyQt6.QtCore import QFile, QLockFile

JOURNAL = ".photosorter-last.jsonl"


def hide_journal(path):
    attributes = path.stat().st_file_attributes
    if not attributes & stat.FILE_ATTRIBUTE_HIDDEN:
        flags = attributes | stat.FILE_ATTRIBUTE_HIDDEN
        if not ctypes.windll.kernel32.SetFileAttributesW(str(path), flags):
            raise ctypes.WinError()



def validate_destination(root, source=None):
    if not root.is_dir() or root.resolve(strict=True) != root:
        raise OSError(f"Папка назначения недоступна или изменилась. Выберите другую в настройках.\n{root}")
    output = root / OUTPUT
    if linked(output) or (output.exists() and not output.is_dir()):
        raise OSError(f"Невозможно использовать папку результата.\n{output}")
    if source is not None and source.is_relative_to(output):
        raise OSError("Папка результата совпадает с исходной или содержит её. Выберите другое место в настройках.")


def hide_existing_journal(root):
    output = root / OUTPUT
    journal = output / JOURNAL
    if not linked(output) and not linked(journal) and journal.is_file():
        hide_journal(journal)


def safe_folder(root, relative, created):
    folder = root
    for part in (Path(OUTPUT) / relative).parts:
        folder /= part
        if linked(folder) or not folder.resolve().is_relative_to(root):
            raise OSError("Недопустимый путь результата")
        if not folder.exists():
            folder.mkdir()
            created.add(folder)
    return folder


def copy_one(photo, folder, stem, counters, convert=False):
    extension = ".jpg" if convert else photo.path.suffix
    key = (folder, stem, extension)
    while True:
        number = counters[key]
        counters[key] += 1
        suffix = f"_{number:03}" if number else ""
        target = folder / (stem + suffix + extension)
        try:
            stream = target.open("xb")
            break
        except FileExistsError:
            continue
    try:
        checksum = hashlib.sha256()
        with stream, photo.path.open("rb") as source:
            if photo.signature is not None and signature(photo.path) != photo.signature:
                raise OSError("Файл изменился после анализа")
            if convert:
                if photo.digest is not None:
                    if hashlib.file_digest(source, "sha256").hexdigest() != photo.digest:
                        raise OSError("Снимок изменился после анализа")
                    source.seek(0)
                data = jpeg_bytes(source)
                if len(data) > shutil.disk_usage(folder).free:
                    raise OSError("Недостаточно свободного места для JPEG")
                checksum.update(data)
                stream.write(data)
            else:
                while chunk := source.read(1024 * 1024):
                    checksum.update(chunk)
                    stream.write(chunk)
        if photo.signature is not None and signature(photo.path) != photo.signature:
            raise OSError("Файл изменился при копировании")
        if not convert and photo.digest is not None and checksum.hexdigest() != photo.digest:
            raise OSError("Снимок изменился после анализа")
        return target, checksum.hexdigest()
    except Exception:
        target.unlink(missing_ok=True)
        raise


def create_shortcut(target, folder):
    temporary = folder / (uuid4().hex + ".lnk")
    source = QFile(str(target))
    try:
        if not source.link(str(temporary)):
            raise OSError(source.errorString())
        number = 0
        while True:
            suffix = f"_{number:03}" if number else ""
            link = folder / f"{target.name}{suffix}.lnk"
            try:
                return temporary.rename(link)
            except FileExistsError:
                number += 1
    finally:
        temporary.unlink(missing_ok=True)


def record_file(log, output, created, path, checksum=None):
    try:
        info = path.stat()
        record = [str(path.relative_to(output)), checksum or digest(path),
                  info.st_ino, info.st_mtime_ns,
                  [str(d.relative_to(output)) for d in path.parents if d in created and d != output]]
        log.write(json.dumps(record, ensure_ascii=False) + "\n")
        log.flush()
    except Exception:
        path.unlink(missing_ok=True)
        raise


def lock_output(root):
    lock = QLockFile(str(root / OUTPUT / ".photosorter.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock():
        raise OSError("Папка занята другой сортировкой или недоступна")
    return lock


def save_batch(library, plan, task):
    root = library.result_root
    validate_destination(root, library.root)
    created = set()
    output = safe_folder(root, Path(), created)
    lock = lock_output(root)
    journal = output / JOURNAL
    temp = output / (uuid4().hex + ".tmp")
    counters = defaultdict(int)
    try:
        with temp.open("x", encoding="utf8") as log:
            for i, entry in enumerate(plan, 1):
                task.check()
                photo = entry.photo
                try:
                    if linked(photo.path) or not photo.path.resolve().is_relative_to(library.root):
                        raise OSError("Исходный путь изменился")
                    dest = safe_folder(root, entry.folder, created)
                    target, checksum = copy_one(photo, dest, entry.stem, counters, library.needs_jpeg(photo))
                    record_file(log, output, created, target, checksum)
                    task.copies += 1
                    task.done += 1
                except OSError as exc:
                    library.errors.append(f"{photo.path.name} — {exc}")
                else:
                    for folder in entry.shortcuts:
                        try:
                            dest = safe_folder(root, folder, created)
                            link = create_shortcut(target, dest)
                            record_file(log, output, created, link)
                            task.shortcuts += 1
                        except OSError as exc:
                            library.errors.append(f"{target.name} — ярлык в {folder}: {exc}")
                task.tick(i, len(plan), "Копирование", photo.path)
    finally:
        try:
            if task.copies:
                try:
                    hide_journal(temp)
                except OSError:
                    pass
                temp.replace(journal)
                try:
                    hide_existing_journal(root)
                except OSError as exc:
                    library.errors.append(f"Не удалось скрыть журнал сортировки — {exc}")
            else:
                temp.unlink(missing_ok=True)
        finally:
            lock.unlock()


def undo(root, task):
    validate_destination(root)
    output = root / OUTPUT
    journal = output / JOURNAL
    if linked(output) or linked(journal) or not journal.is_file():
        raise OSError("Журнал последней сортировки недоступен")
    lock = lock_output(root)
    try:
        lines = journal.read_text("utf8").splitlines()
        folders = set()
        for i, line in enumerate(reversed(lines), 1):
            task.check()
            relative, checksum, inode, modified, dirs = json.loads(line)
            path = output / relative
            shortcut = path.suffix.lower() == ".lnk" and (
                path.parent.parent == output / PEOPLE or
                (path.parent.parent.parent == output / PEOPLE and
                 (path.parent.name.isdecimal() or path.parent.name == "Дата неизвестна"))
            )
            try:
                if (not path.resolve().is_relative_to(output) or linked(path)
                        or (not shortcut and path.suffix.lower() not in SUPPORTED)):
                    raise OSError("Путь изменён")
                if path.exists():
                    info = path.stat()
                    if (info.st_ino != inode or info.st_mtime_ns != modified
                            or digest(path) != checksum):
                        raise OSError("Копия изменена и сохранена")
                    path.unlink()
                    if shortcut:
                        task.shortcuts += 1
                    else:
                        task.done += 1
                folders.update(output / d for d in dirs if output / d in path.parents)
            except OSError as exc:
                task.errors.append(f"{path.name} — {exc}")
            task.tick(i, len(lines), "Отмена сортировки", None)
        for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
            if folder != output and folder.resolve().is_relative_to(output) and not linked(folder):
                try:
                    folder.rmdir()
                except OSError:
                    pass
        if not task.errors:
            journal.unlink()
    finally:
        lock.unlock()
