from datetime import datetime
from io import BytesIO
from pathlib import Path
import re

import av
from PIL import Image, PngImagePlugin
from pillow_heif import register_heif_opener

register_heif_opener()
HEIF = {".heic", ".heif"}
PHOTOS = {".jpg", ".jpeg", ".png"} | HEIF
VIDEOS = {".mp4", ".mov", ".m4v"}
SUPPORTED = PHOTOS | VIDEOS


def video_date(tags):
    for key in ("com.apple.quicktime.creationdate", "creation_time", "date"):
        value = tags.get(key, "").strip()
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            continue
        if stamp.year >= 1900 and stamp.date().isoformat() != "1904-01-01":
            return stamp
    return None


def video_position(tags):
    for key in ("com.apple.quicktime.location.iso6709", "location", "location-eng"):
        value = tags.get(key, "").strip()
        match = re.match(r"^([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)(?=[+\-/]|$)", value)
        if match:
            lat, lon = map(float, match.groups())
            if abs(lat) <= 90 and abs(lon) <= 180:
                return lat, lon
    return None


def read_video(path):
    with av.open(str(path), metadata_errors="replace") as container:
        if not container.streams.video:
            raise ValueError("Нет видеодорожки")
        track = container.streams.video[0]
        tags = {key.lower(): value for source in (track.metadata, container.metadata)
                for key, value in source.items()}
        return video_date(tags), video_position(tags)


def video_frame(path, size):
    with av.open(str(path), metadata_errors="replace") as container:
        frame = next(container.decode(video=0))
        image = frame.to_image()
        image.thumbnail((size, size))
        if frame.rotation:
            image = image.rotate(frame.rotation, expand=True)
        return image.convert("RGB")


def metadata_exif(image):
    if image.format != "PNG":
        return image.getexif()
    if "exif" not in image.info or "xmp" not in image.info:
        stream = image.fp
        saved = stream.tell()
        try:
            stream.seek(8)
            chunks = PngImagePlugin.PngStream(stream)
            while True:
                kind, offset, length = chunks.read()
                if kind == b"IEND":
                    break
                if kind in (b"eXIf", b"iTXt"):
                    chunks.call(kind, offset, length)
                stream.seek(offset + length + 4)
            image.info.update(chunks.im_info)
        finally:
            stream.seek(saved)
    return Image.Image.getexif(image)


def jpeg_bytes(source):
    try:
        with Image.open(source, formats=["HEIF"]) as image:
            image.load()
            metadata = {key: image.info[key] for key in ("exif", "icc_profile", "xmp") if image.info.get(key)}
            if "A" in image.getbands():
                rgb = Image.new("RGB", image.size, "white")
                rgb.paste(image, mask=image.getchannel("A"))
            else:
                rgb = image.convert("RGB")
            with BytesIO() as encoded:
                rgb.save(encoded, format="JPEG", quality=95, **metadata)
                return encoded.getvalue()
    except (OSError, ValueError, TypeError, SyntaxError, RuntimeError, OverflowError) as exc:
        raise OSError(f"Не удалось преобразовать фото в JPEG — {exc}") from exc


def heif_image(path, size):
    with Image.open(Path(path), formats=["HEIF"]) as image:
        image.thumbnail((size, size))
        return image.convert("RGB")
