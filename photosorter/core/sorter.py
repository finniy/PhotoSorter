from pathlib import Path

from PIL import Image

from photosorter.recognition.faces import Recognizer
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


def analyze(root, options, report, errors, inspect=None, check=None):
    date, place, people, recursive = options[:4]
    fallback = options[4] if date and len(options) > 4 else None
    mode = options[7] if len(options) > 7 else "all"
    extensions = set() if mode == "video" else PHOTOS.copy()
    if mode != "photo" and (date or place):
        extensions.update(VIDEOS)
    files = scan(root, recursive, errors, check, extensions)
    plan = []
    if not files:
        return plan, {}
    places = Places() if place else None
    faces = Recognizer() if people and mode != "video" else None
    for i, path in enumerate(files, 1):
        if check:
            check()
        try:
            if path.suffix.lower() in VIDEOS:
                stamp, position = read_video(path)
                labels = [""]
                if inspect:
                    inspect(path, None)
            else:
                with Image.open(path, formats=["JPEG", "PNG", "HEIF"]) as image:
                    exif = metadata_exif(image)
                    stamp = shooting_time(exif, xmp_data(image)) or iptc_time(image)
                    position = coordinates(exif) if place else None
                    labels = faces.groups(image, check) if faces else [""]
                    if inspect:
                        inspect(path, image)
            if stamp is None and fallback:
                stamp = file_time(path, fallback)
            parts = []
            if date and places:
                year = str(stamp.year) if stamp else "Дата неизвестна"
                parts = [year, places.folders(position)[-1]]
            elif date:
                if stamp:
                    parts = [str(stamp.year), MONTHS[stamp.month - 1]]
                else:
                    parts = ["Дата неизвестна"]
            elif places:
                parts = places.folders(position)
            stem = stamp.strftime("%Y-%m-%d_%H-%M-%S") if stamp else path.stem
            plan.append((path, stem, [Path(*parts) / label for label in labels]))
        except Exception as exc:
            if check:
                check()
            errors.append(f"{path.name} — не удалось обработать файл ({exc})")
        report(i, len(files), "Анализ")
    return plan, faces.previews if faces else {}
