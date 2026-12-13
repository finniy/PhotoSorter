from contextlib import contextmanager
import struct

from PIL import Image


class DamagedPhoto(Exception):
    pass


@contextmanager
def decoding():
    try:
        yield
    except (OSError, ValueError, SyntaxError, EOFError, struct.error) as exc:
        if isinstance(exc, OSError) and (exc.errno is not None or getattr(exc, "winerror", None)):
            raise
        if any(s in str(exc).lower() for s in ("unsupported", "not supported", "not available", "out of memory")):
            raise
        raise DamagedPhoto(str(exc)) from exc


def check_boxes(stream, size):
    offset = 0
    while offset < size:
        stream.seek(offset)
        header = stream.read(8)
        if len(header) != 8:
            raise DamagedPhoto()
        length = int.from_bytes(header[:4], "big")
        if length == 0:
            return
        if length == 1:
            length = int.from_bytes(stream.read(8), "big")
            if length < 16:
                raise DamagedPhoto()
        if length < 8 or offset + length > size:
            raise DamagedPhoto()
        offset += length


def check_structure(stream, size, check):
    header = stream.read(16)
    if not header:
        raise DamagedPhoto()
    if header.startswith(b"\xff\xd8"):
        end = size
        while end > 1:
            check()
            start = max(0, end - 65536)
            stream.seek(start)
            if b"\xff\xd9" in stream.read(end - start):
                return
            end = start + 1
        raise DamagedPhoto()
    if header.startswith(b"\x89PNG"):
        if size < 45:
            raise DamagedPhoto()
        stream.seek(0)
        with decoding(), Image.open(stream, formats=["PNG"]) as png:
            png.verify()
            stream.seek(-8, 1)
            if stream.read(12) != b"\x00\x00\x00\x00IEND\xaeB\x60\x82":
                raise DamagedPhoto()
        return
    if header[4:8] == b"ftyp" and header[8:12] in (
            b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis"):
        check_boxes(stream, size)
        return
    raise ValueError("Неизвестный или неподдерживаемый формат изображения")


@contextmanager
def checked_image(path, size, check):
    with path.open("rb") as stream:
        check_structure(stream, size, check)
        stream.seek(0)
        with decoding():
            image = Image.open(stream, formats=["JPEG", "PNG", "HEIF"])
        with image:
            yield image
