"""Only remove temporary directories created and marked by this application."""

import os
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path

from .config import ITEM_ID

MARKER = ".altvoice-job"


def owned(path):
    key = path.name.removeprefix("altvoice-")
    if not path.name.startswith("altvoice-") or not ITEM_ID.fullmatch(key):
        return False
    marker = path / MARKER
    try:
        return (
            not path.is_symlink()
            and path.is_dir()
            and not marker.is_symlink()
            and marker.is_file()
            and marker.stat().st_size == 32
            and marker.read_bytes() == key.encode()
        )
    except OSError:
        return False


def create(settings):
    key = uuid.uuid4().hex
    path = settings.cache / ("altvoice-" + key)
    path.mkdir(mode=0o700)
    (path / MARKER).write_bytes(key.encode())
    return path


def discard(path):
    if owned(path):
        shutil.rmtree(path)


@contextmanager
def workspace(settings):
    path = create(settings)
    try:
        yield path
    finally:
        discard(path)


def storage(settings):
    seen = set()
    sizes = {}
    for name, root in (
        ("songs", settings.songs),
        ("voices", settings.voices),
        ("works", settings.results),
        ("cache", settings.cache),
    ):
        total = 0
        for base, _, names in os.walk(root):
            for item in names:
                path = Path(base) / item
                try:
                    stat = path.lstat()
                    identity = stat.st_dev, stat.st_ino
                    if not path.is_symlink() and path.is_file() and identity not in seen:
                        seen.add(identity)
                        total += stat.st_size
                except FileNotFoundError:
                    continue
        sizes[name] = total
    return {**sizes, "free": shutil.disk_usage(settings.data).free}
