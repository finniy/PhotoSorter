from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import re

from .media_formats import HEIF, VIDEOS
from .sorter import OUTPUT, analyze

@dataclass
class Photo:
    path: Path
    digest: str | None
    screen: bool
    duplicate: bool = False
    signature: tuple | None = None
    damaged: bool = False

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
    destination: Path | None = None
    check_damage: bool = False
    convert_heif: bool = False
    date_grouping: str = "year_month"

    def output_folder(self, folder):
        if not self.options[0] or self.options[1] or len(folder.parts) != 2:
            return folder
        if self.date_grouping == "year":
            return folder.parent
        return folder

    def needs_jpeg(self, photo):
        return (self.convert_heif and photo.path.suffix.lower() in HEIF
                and not photo.duplicate and not photo.damaged)

    @property
    def result_root(self):
        return self.destination or self.root

    def load(self, task):
        buckets = defaultdict(list)

        def progress(i, total, stage, path):
            self.total = total
            task.tick(i, total, stage, path)

        def register(path, checksum, screen, stamp, damaged=False):
            photo = Photo(path, checksum, screen, signature=stamp, damaged=damaged)
            self.photos[path] = photo
            if checksum is not None and not damaged:
                group = buckets[checksum]
                photo.duplicate = bool(group)
                group.append(photo)
                if len(group) == 2:
                    self.exact[len(self.exact) + 1] = group

        self.raw, self.faces = analyze(self.root, self.options, progress, self.errors, register, task.check,
                                       self.check_damage)

    def plan(self):
        plan = []
        only_damaged = self.check_damage and not any(self.options[:3] + self.options[5:7])
        for path, stem, folders in self.raw:
            photo = self.photos[path]
            if photo.damaged:
                plan.append(PlannedFile(photo, path.stem, Path("Повреждённые фотографии")))
                continue
            if only_damaged:
                continue
            if photo.duplicate:
                plan.append(PlannedFile(photo, stem, Path("Дубликаты")))
                continue
            if photo.screen:
                plan.append(PlannedFile(photo, stem, Path("Скриншоты")))
                continue
            if photo.video or not self.options[2]:
                plan.append(PlannedFile(photo, stem, self.output_folder(folders[0])))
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
            plan.append(PlannedFile(photo, stem, self.output_folder(primary), tuple(shortcuts)))
        return plan


def valid_name(name):
    if not name:
        return True
    return (len(name) <= 80 and not name.endswith(".")
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name.split(".")[0].strip(), re.I))
