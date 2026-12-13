from collections import Counter
import hashlib


BLOCK = 32768


def signature(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns, info.st_birthtime_ns, info.st_ino


def digest(path, check=None):
    with path.open("rb") as stream:
        if check is None:
            return hashlib.file_digest(stream, "sha256").hexdigest()
        checksum = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            check()
            checksum.update(chunk)
        return checksum.hexdigest()


def sample(path):
    with path.open("rb") as stream:
        first = stream.read(BLOCK)
        stream.seek(-BLOCK, 2)
        return hashlib.sha256(first + stream.read(BLOCK)).digest()


def candidates(sizes, run):
    counts = Counter(sizes.values())
    possible = [path for path, size in sizes.items() if counts[size] > 1]
    large = [path for path in possible if sizes[path] > 2 * BLOCK]
    samples = run(large, sample, "Сравнение фрагментов")
    frequencies = Counter((sizes[p], value) for p, value in samples.items())
    return [p for p in possible if sizes[p] <= 2 * BLOCK or
            (p in samples and frequencies[sizes[p], samples[p]] > 1)]
