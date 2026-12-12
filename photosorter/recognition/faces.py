from functools import lru_cache
import os
from pathlib import Path

import onnxruntime as ort
import cv2
import numpy as np
from PIL import Image, ImageOps

from .profiles import profiles, sensitivity

MODELS = Path(__file__).resolve().parents[2] / "models"
THRESHOLDS = (0.50, 0.39, 0.31)


def normalized(vector):
    return vector / max(np.linalg.norm(vector), 1e-8)


@lru_cache(maxsize=1)
def models():
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 1)
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return tuple(ort.InferenceSession(str(MODELS / name), options, providers=["CPUExecutionProvider"])
                 for name in ("det_10g.onnx", "w600k_r50.onnx"))


@lru_cache(maxsize=3)
def anchors(stride):
    side = 640 // stride
    y, x = np.indices((side, side), dtype=np.float32)
    return np.repeat(np.column_stack((x.ravel(), y.ravel())) * stride, 2, axis=0)


def detect(view, left, top, threshold):
    detector, _ = models()
    height, width = view.shape[:2]
    scale = 640 / max(height, width)
    size = max(1, round(width * scale)), max(1, round(height * scale))
    canvas = np.zeros((640, 640, 3), dtype=np.uint8)
    canvas[:size[1], :size[0]] = cv2.resize(view, size)
    blob = cv2.dnn.blobFromImage(canvas, 1 / 128, mean=(127.5,) * 3)
    outputs = detector.run(None, {detector.get_inputs()[0].name: blob})
    for i, stride in enumerate((8, 16, 32)):
        scores = outputs[i].reshape(-1)
        selected = np.flatnonzero(scores >= threshold)
        centers = anchors(stride)[selected]
        distances = outputs[i + 3].reshape(-1, 4)[selected] * stride
        points = outputs[i + 6].reshape(-1, 5, 2)[selected] * stride + centers[:, None]
        for center, offsets, landmarks, score in zip(centers, distances, points, scores[selected]):
            x, y = center - offsets[:2]
            w, h = offsets[:2] + offsets[2:]
            if x + w / 2 >= size[0] or y + h / 2 >= size[1] or min(w, h) < 9:
                continue
            box = [float(x / scale + left), float(y / scale + top), float(w / scale), float(h / scale)]
            yield box, float(score), landmarks / scale + (left, top)


def aligned_face(pixels, points):
    template = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                         [41.5493, 92.3655], [70.7299, 92.2041]])
    x, y = points.T
    one = np.ones(5)
    zero = np.zeros(5)
    matrix = np.vstack((np.column_stack((x, -y, one, zero)), np.column_stack((y, x, zero, one))))
    a, b, tx, ty = np.linalg.lstsq(matrix, template.T.ravel(), rcond=None)[0]
    return cv2.warpAffine(pixels, np.array([[a, -b, tx], [b, a, ty]]), (112, 112))


def extract(image, level=1, check=None):
    _, encoder = models()
    frame = ImageOps.exif_transpose(image).convert("RGB")
    frame.thumbnail((3200, 3200))
    pixels = np.asarray(frame)
    width, height = frame.size
    threshold = (0.60, 0.48, 0.38)[level]
    detections = list(detect(pixels, 0, 0, threshold))
    if max(width, height) >= 900:
        tile = min(1500, round(max(width, height) * 0.56))
        def origins(length):
            if length <= tile:
                return [0]
            count = int(np.ceil((length - tile) / (tile * 0.8)))
            return np.linspace(0, length - tile, count + 1, dtype=int)
        for y in origins(height):
            for x in origins(width):
                if check:
                    check()
                detections.extend(detect(pixels[y:y + tile, x:x + tile], x, y, threshold))
    if not detections:
        return []
    boxes, scores, points = zip(*detections)
    keep = cv2.dnn.NMSBoxes(list(boxes), list(scores), threshold, 0.38)
    samples = []
    for index in np.asarray(keep).flatten():
        if check:
            check()
        crop = aligned_face(pixels, points[index])
        blob = cv2.dnn.blobFromImage(crop, 1 / 127.5, mean=(127.5,) * 3)
        vector = encoder.run(None, {encoder.get_inputs()[0].name: blob})[0].flatten()
        samples.append((normalized(vector), crop))
    return samples


def reference_faces(path):
    with Image.open(path, formats=["JPEG", "PNG", "HEIF"]) as image:
        faces = extract(image, 2)
    return [(v, cv2.imencode(".jpg", cv2.cvtColor(crop, cv2.COLOR_RGB2BGR))[1].tobytes())
            for v, crop in faces]


class Recognizer:
    def __init__(self):
        self.level = sensitivity()
        self.references = {}
        for profile in profiles():
            if profile.enabled and profile.samples:
                vectors = np.stack([sample[0] for sample in profile.samples])
                self.references[profile.name] = (vectors, normalized(vectors.mean(axis=0)))
        if not self.references:
            raise ValueError("Добавьте человека и образцы лица во вкладке «Люди».")
        models()
        self.previews = {name: [] for name in self.references}

    def groups(self, image, check=None):
        matched = set()
        for vector, crop in extract(image, self.level, check):
            scores = []
            for name, (samples, center) in self.references.items():
                score = 0.7 * float((samples @ vector).max()) + 0.3 * float(center @ vector)
                scores.append((score, name))
            scores.sort(reverse=True)
            best, name = scores[0]
            if best < THRESHOLDS[self.level]:
                continue
            if len(scores) > 1 and best - scores[1][0] < (0.07, 0.045, 0.03)[self.level]:
                continue
            if name not in matched and len(self.previews[name]) < 5:
                self.previews[name].append(Image.fromarray(crop))
            matched.add(name)
        return sorted(matched) or ["Лица не найдены"]
