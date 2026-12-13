from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import nullcontext
from copy import copy
import os
from pathlib import Path

from PIL import Image

from photosorter.recognition.duplicates import candidates, digest, signature
from photosorter.recognition.faces import Recognizer
from photosorter.recognition.integrity import DamagedPhoto, checked_image, decoding
from photosorter.recognition.screenshots import is_screen
from photosorter.recognition.dates import xmp_data, shooting_time, iptc_time, file_time
from photosorter.recognition.places import Places, coordinates
from .media_formats import PHOTOS, VIDEOS, metadata_exif, read_video

OUTPUT = "Отсортировано"
MONTHS = "Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь Декабрь".split()


def linked(path):
    return path.is_symlink() or path.is_junction()


def scan(root, recursive, errors, check=None, extensions=PHOTOS):
    files = []
    for folder, dirs, names in root.walk(on_error=lambda e: errors.append(str(e))):
        dirs[:] = sorted(d for d in dirs if recursive and d.casefold() != OUTPUT.casefold()
                         and not linked(folder / d))
        for name in sorted(names):
            if check:
                check()
            path = folder / name
            if path.suffix.lower() in extensions and not linked(path) and path.is_file():
                files.append(path)
    return files


def ordered(pool, paths, process, limit, check):
    pending = deque()
    paths = iter(paths)
    while True:
        check()
        while len(pending) < limit:
            path = next(paths, None)
            if path is None:
                break
            pending.append((path, pool.submit(process, path)))
        if not pending:
            break
        path, job = pending.popleft()
        while not job.done():
            check()
            wait([job], timeout=0.1)
        check()
        yield path, job


def analyze(root, options, report, errors, register, check, check_damage=False):
    date, place, people, recursive, source, duplicates, screens, mode = options
    fallback = source if date else None
    extensions = set() if mode == "video" else PHOTOS.copy()
    if mode != "photo" and (date or place):
        extensions.update(VIDEOS)
    files = scan(root, recursive, errors, check, extensions)
    if not files:
        return [], {}

    places = Places() if place else None
    faces = Recognizer() if people and mode != "video" else None
    workers = min(os.cpu_count() or 1, len(files), 2 if faces else 3 if screens else 6)
    stamps = {}
    failed = set()
    skip_faces = set()
    hashes = {}
    plan = []

    def failure(path, exc):
        check()
        failed.add(path)
        errors.append(f"{path.name} — не удалось обработать файл ({exc})")

    def run(paths, function, stage):
        results = {}
        jobs = ordered(pool, paths, function, workers * 2, check)
        for i, (path, job) in enumerate(jobs, 1):
            try:
                results[path] = job.result()
            except OSError as exc:
                failure(path, exc)
            report(i, len(paths), stage, path)
        return results

    def read(path, retry=False):
        check()
        initial = stamps.get(path) or signature(path)
        screen = False
        labels = [""]
        previews = {}
        if path.suffix.lower() in VIDEOS:
            stamp, position = read_video(path)
        else:
            source_image = (checked_image(path, initial[0], check) if check_damage else
                            Image.open(path, formats=["JPEG", "PNG", "HEIF"]))
            try:
                with source_image as image:
                    exif = metadata_exif(image)
                    stamp = shooting_time(exif, xmp_data(image)) or iptc_time(image)
                    position = coordinates(exif) if place else None
                    if faces and (retry or path not in skip_faces):
                        if check_damage:
                            with decoding():
                                image.load()
                        recognizer = copy(faces)
                        recognizer.previews = {name: [] for name in faces.references}
                        labels = recognizer.groups(image, check)
                        previews = recognizer.previews
                    if screens:
                        with decoding() if check_damage else nullcontext():
                            screen = is_screen(path, image)
            except DamagedPhoto:
                if signature(path) != initial:
                    raise OSError("Файл изменился во время анализа")
                return initial, None, None, None, False, {}
        if stamp is None and fallback:
            stamp = file_time(path, fallback)
        if signature(path) != initial:
            raise OSError("Файл изменился во время анализа")
        return initial, stamp, position, labels, screen, previews

    with ThreadPoolExecutor(max_workers=workers) as pool:
        if duplicates:
            photos = [path for path in files if path.suffix.lower() in PHOTOS]
            stamps = run(photos, signature, "Сравнение размеров")
            sizes = {path: info[0] for path, info in stamps.items()}
            matches = candidates(sizes, run)
            hashes = run(matches, lambda p: digest(p, check), "Проверка дубликатов")
            seen = set()
            for path, checksum in hashes.items():
                if checksum in seen:
                    skip_faces.add(path)
                seen.add(checksum)

        processed = set()
        jobs = ordered(pool, (p for p in files if p not in failed), read, workers * 2, check)
        for i, (path, job) in enumerate(jobs, len(failed) + 1):
            try:
                result = job.result()
                checksum = hashes.get(path)
                if faces and path in skip_faces and checksum not in processed and result[3] is not None:
                    result = read(path, retry=True)
                initial, stamp, position, labels, screen, previews = result
                if labels is None:
                    register(path, checksum, False, initial, damaged=True)
                    plan.append((path, path.stem, []))
                    continue
                parts = []
                if date and places:
                    year = str(stamp.year) if stamp else "Дата неизвестна"
                    parts = [year, places.folders(position)[-1]]
                elif date:
                    parts = [str(stamp.year), MONTHS[stamp.month - 1]] if stamp else ["Дата неизвестна"]
                elif places:
                    parts = places.folders(position)
                stem = stamp.strftime("%Y-%m-%d_%H-%M-%S") if stamp else path.stem
                folders = [Path(*parts) / label for label in labels]
                register(path, checksum, screen, initial)
                plan.append((path, stem, folders))
                if checksum is not None:
                    processed.add(checksum)
                for name, crops in previews.items():
                    current = faces.previews[name]
                    current.extend(crops[:5 - len(current)])
            except Exception as exc:
                failure(path, exc)
            finally:
                report(i, len(files), "Анализ", path)
    return plan, faces.previews if faces else {}
