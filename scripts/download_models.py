from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1] / "models"
URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
HASHES = {
    "det_10g.onnx": "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
    "w600k_r50.onnx": "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43",
}


def verify(path):
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != HASHES[path.name]:
            raise ValueError(f"Контрольная сумма не совпадает. Проверьте файл {path}")


def install():
    ROOT.mkdir(exist_ok=True)
    missing = []
    for name in HASHES:
        path = ROOT / name
        if path.exists():
            verify(path)
        else:
            missing.append(name)
    if missing:
        print("Загрузка InsightFace buffalo_l…")
        with TemporaryDirectory(dir=ROOT) as folder:
            temp = Path(folder)
            archive = temp / "buffalo_l.zip"
            with urlopen(URL, timeout=120) as response, archive.open("wb") as target:
                copyfileobj(response, target)
            with ZipFile(archive) as bundle:
                for name in missing:
                    entry = next(item for item in bundle.namelist() if Path(item).name == name)
                    with bundle.open(entry) as source, (temp / name).open("wb") as target:
                        copyfileobj(source, target)
                    verify(temp / name)
            for name in missing:
                (temp / name).rename(ROOT / name)
    print("Обе модели проверены и готовы к работе.")


if __name__ == "__main__":
    install()
