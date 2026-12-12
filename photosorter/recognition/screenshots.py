import re

from PIL import Image

SCREEN_SIZES = {
    (640, 1136), (720, 1280), (750, 1334), (828, 1792), (1080, 1920),
    (1080, 2340), (1080, 2400), (1125, 2436), (1170, 2532), (1179, 2556),
    (1206, 2622), (1242, 2208), (1242, 2688), (1284, 2778), (1290, 2796),
    (1320, 2868), (768, 1366), (1440, 2560), (2160, 3840),
}


def has_text_rows(mask):
    import cv2
    import numpy as np

    _, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    x, y, width, height, area = stats[1:].T
    glyphs = ((height >= 4) & (height <= 80) & (width >= 1) & (width <= height * 2)
              & (area >= 5) & (area < width * height * 0.96))
    if glyphs.sum() < 8:
        return False

    x, y, height = x[glyphs], y[glyphs], height[glyphs]
    baseline = y + height
    typical = float(np.median(height))
    tolerance = max(1, round(typical * 0.22))
    peaks = np.bincount(baseline, minlength=mask.shape[0] + 1)
    votes = np.convolve(peaks, np.ones(2 * tolerance + 1, dtype=int), mode="same")
    rows = 0
    letters = 0
    while votes.max() >= 4:
        center = int(votes.argmax())
        votes[max(0, center - int(typical)):center + int(typical) + 1] = 0
        aligned = np.abs(baseline - center) <= tolerance
        line_height = np.median(height[aligned])
        line = aligned & (height >= line_height * 0.55) & (height <= line_height * 1.65)
        if line.sum() < 4:
            continue
        positions = np.sort(x[line])
        gaps = np.diff(positions)
        breaks = np.flatnonzero(gaps > line_height * 2.2) + 1
        runs = np.split(positions, breaks)
        count = sum(len(run) for run in runs if len(run) >= 4 and np.ptp(run) >= line_height * 1.4)
        if count:
            rows += 1
            letters += count
            if rows >= 2 and letters >= 10:
                return True
    return False


def looks_like_text_screen(image):
    import cv2
    import numpy as np

    if min(image.size) < 60:
        return False
    if image.format == "JPEG":
        image.draft("RGB", (800, 800))
    gray = image.convert("L")
    gray.thumbnail((1440, 1440))
    pixels = np.asarray(gray)
    histogram = np.bincount(pixels.ravel(), minlength=256)
    band = np.convolve(histogram, np.ones(13, dtype=int), mode="same")
    background = int(band.argmax())
    if band[background] < pixels.size * 0.40 and histogram.max() < pixels.size * 0.20:
        return False
    if background >= 160:
        ink = pixels < background - 75
    elif background <= 100:
        ink = pixels > background + 75
    else:
        return False
    contrast = cv2.absdiff(pixels, background)
    panel = cv2.dilate((contrast <= 12).astype(np.uint8), np.ones((9, 9), np.uint8))
    return has_text_rows(panel & ink.astype(np.uint8))


def is_screen(path, image):
    if re.search(r"screenshot|screen[\s_-]*(shot|capture)|скриншот|снимок[\s_-]*экрана",
                 path.stem, re.I):
        return True
    exif = Image.Image.getexif(image)
    if exif.get(272):
        return False
    if image.format == "PNG" and tuple(sorted(image.size)) in SCREEN_SIZES:
        return True
    return looks_like_text_screen(image)
