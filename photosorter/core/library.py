from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import re

from photosorter.recognition.duplicates import digest
from photosorter.recognition.screenshots import is_screen
from .media_formats import VIDEOS
from .sorter import OUTPUT, analyze

@dataclass
class Photo:
    path: Path
    digest: str
    screen: bool
    duplicate: bool = False

    @property
    def video(self):
        return self.path.suffix.lower() in VIDEOS


PEOPLE = Path("Люди")


@dataclass(frozen=True)
class PlannedFile:
    photo: Photo
    stem: str
    folder: Path
    shortcuts: tuple[Path, ...] = ()

    @property
    def people(self):
        return tuple(folder.parts[1] for folder in self.shortcuts)


@dataclass
class Library:
    root: Path
    options: list
    errors: list = field(default_factory=list)
    photos: dict = field(default_factory=dict)
    exact: dict = field(default_factory=dict)
    total: int = 0

    def inspect(self, path, image):
        screen = self.options[6] and image is not None and is_screen(path, image)
        self.photos[path] = Photo(path, digest(path), screen)

    def load(self, task):
        def progress(i, total, stage):
            self.total = total
            task.tick(i, total, stage, self.current)

        def inspect(path, image):
            self.current = path
            self.inspect(path, image)
            photo = self.photos[path]
            if self.options[5] and not photo.video:
                group = buckets[photo.digest]
                photo.duplicate = bool(group)
                group.append(photo)
                if len(group) == 2:
                    self.exact[len(self.exact) + 1] = group

        buckets = defaultdict(list)

        self.current = None
        self.raw, self.faces = analyze(self.root, self.options, progress, self.errors, inspect, task.check)
        self.photos = {path: self.photos[path] for path, _, _ in self.raw}

    def plan(self):
        plan = []
        for path, stem, folders in self.raw:
            photo = self.photos[path]
            if photo.duplicate:
                plan.append(PlannedFile(photo, stem, Path("Дубликаты")))
                continue
            if photo.screen:
                plan.append(PlannedFile(photo, stem, Path("Скриншоты")))
                continue
            if photo.video or not self.options[2]:
                plan.append(PlannedFile(photo, stem, folders[0]))
                continue

            primary = folders[0].parent if any(self.options[:2]) else Path("Фото")
            shortcuts = {}
            for folder in folders:
                name = folder.name
                if name not in self.faces:
                    continue
                if not valid_name(name):
                    raise ValueError(f"Недопустимое имя папки: {name}")
                album = PEOPLE / name
                if self.options[0]:
                    album /= primary.parts[0]
                shortcuts[album] = None
            plan.append(PlannedFile(photo, stem, primary, tuple(shortcuts)))
        return plan


def valid_name(name):
    if not name:
        return True
    return (len(name) <= 80 and not name.endswith(".")
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name.split(".")[0].strip(), re.I))
