from datetime import datetime
import re
from xml.etree import ElementTree

from PIL import IptcImagePlugin


def xmp_data(image):
    if image.info.get("xmp"):
        return image.info["xmp"]
    for marker, data in getattr(image, "applist", ()):
        if marker == "APP1" and data.startswith((b"XMP\x00", b"<?xpacket")):
            start = data.find(b"<?xpacket")
            if start >= 0:
                return data[start:]
    return None


def shooting_time(exif, xmp=None):
    try:
        value = exif.get_ifd(34665).get(36867) or exif.get(36867)
        return datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
    except (ValueError, TypeError, OSError, SyntaxError):
        pass

    if not xmp:
        return None
    try:
        tree = ElementTree.fromstring(xmp)
    except (ElementTree.ParseError, ValueError, LookupError):
        return None
    for field in ("{http://ns.adobe.com/exif/1.0/}DateTimeOriginal",
                  "{http://ns.adobe.com/photoshop/1.0/}DateCreated"):
        for node in tree.iter():
            value = node.text if node.tag == field else node.get(field)
            if not value:
                continue
            value = value.strip()
            try:
                if value[4:5] == ":":
                    return datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
                return datetime.fromisoformat(value)
            except ValueError:
                continue
    return None


def iptc_time(image):
    try:
        fields = IptcImagePlugin.getiptcinfo(image) or {}
        day = fields.get((2, 55), b"").strip()
        if not re.fullmatch(rb"[0-9]{8}", day):
            return None
        stamp = datetime.strptime(day.decode("ascii"), "%Y%m%d")
    except (ValueError, TypeError, OSError, SyntaxError, AttributeError, IndexError):
        return None
    clock = fields.get((2, 60))
    if isinstance(clock, bytes) and re.match(rb"[0-9]{6}", clock):
        try:
            time = datetime.strptime(clock[:6].decode("ascii"), "%H%M%S").time()
            return datetime.combine(stamp.date(), time)
        except ValueError:
            pass
    return stamp


def file_time(path, source):
    try:
        info = path.stat()
        if source == "created":
            return datetime.fromtimestamp(info.st_birthtime)
        if source == "modified":
            return datetime.fromtimestamp(info.st_mtime)
    except (OSError, OverflowError, ValueError, AttributeError):
        return None
    return None
