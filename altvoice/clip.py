"""Canonical 16-bit mono WAV clips, with no tags or embedded source file names."""

import hashlib
import io
import os
import tempfile
import wave
from pathlib import Path

from .config import SR, Problem, clean_text, safe_id

MAX_CLIP = SR * 15 * 2 + 44


def pack(pcm):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, SR, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return stream.getvalue()


def check_entry(item):
    if not isinstance(item, dict) or set(item) != {"id", "name", "label", "size"}:
        raise Problem("音色目录格式异常，已保留本机数据。")
    safe_id(item["id"], voice=True)
    for key in ("name", "label"):
        if clean_text(item[key]) != item[key]:
            raise Problem("音色名称格式异常。")
    size = item["size"]
    if type(size) is not int or not 44 + 2 * SR * 3 <= size <= MAX_CLIP or size % 2:
        raise Problem("音色应为 3 到 15 秒的单声道 WAV。")
    return item


def validate(item, blob):
    check_entry(item)
    if len(blob) != item["size"] or hashlib.sha256(blob).hexdigest() != item["id"]:
        raise Problem("音色校验未通过，请重新下载或检查原件。")
    if pack(blob[44:]) != blob:
        raise Problem("音色文件格式无效，未写入音色库。")
    return blob


def local_bytes(folder, item):
    path = folder / (safe_id(item["id"], True) + ".wav")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_CLIP:
        raise Problem("本机音色不可用，请重新选择。")
    return validate(item, path.read_bytes())


def atomic_write(path: Path, data: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        temp = Path(fp.name)
        try:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
