"""Local paths. The public checkout is never used as the data root."""

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

HOME = Path.home()
SUPPORT = HOME / "Library" / "Application Support"
DEFAULT_ENGINE = SUPPORT / "CodexAudio" / "YingMusic-SVC"
DEFAULT_DATA = HOME / "Desktop" / "AltVoice" / "个人数据"
LEGACY_DATA = HOME / "Desktop" / "工作区" / "AltVoice" / "个人数据"
CHECKOUT = Path(__file__).resolve().parents[1]
CLIP_ID = re.compile("[a-f0-9]{64}")
ITEM_ID = re.compile("[a-f0-9]{32}")
SR = 44100
MAX_TRACK_SECONDS = 12 * 60
MAX_UPLOAD = 250 * 1024**2
MODEL = "UVR_MDXNET_KARA_2.onnx"


class Problem(Exception):
    """Actionable error safe to show in the local UI."""


def configured(key, default):
    return Path(os.environ.get("ALTVOICE_" + key, default)).expanduser().resolve()


def data_root():
    # Keep existing installs on their original library until explicitly moved.
    unused = not DEFAULT_DATA.exists() or (DEFAULT_DATA.is_dir() and not any(DEFAULT_DATA.iterdir()))
    if unused and (LEGACY_DATA / "AltVoice.sqlite3").is_file():
        return configured("DATA", LEGACY_DATA)
    if DEFAULT_DATA.resolve().is_relative_to(CHECKOUT):
        return configured("DATA", SUPPORT / "AltVoice" / "个人数据")
    return configured("DATA", DEFAULT_DATA)


def tool(name):
    local = HOME / ".local/bin" / name
    return str(local) if local.is_file() else shutil.which(name)


@dataclass(frozen=True)
class Settings:
    data: Path = field(default_factory=data_root)
    engine: Path = field(default_factory=lambda: configured("ENGINE", DEFAULT_ENGINE))
    models: Path = field(
        default_factory=lambda: configured("SHARED", DEFAULT_ENGINE.parent / "SeedVC/models")
    )
    separator: Path = field(default_factory=lambda: configured("UVR", SUPPORT / "AudioSeparator/models"))
    port: int = 7863

    def __post_init__(self):
        if self.data.resolve().is_relative_to(CHECKOUT):
            raise Problem("请把个人数据目录放在代码仓库之外。")
        for folder in (self.data, self.songs, self.voices, self.results, self.cache):
            if folder.is_symlink() or folder.resolve().is_relative_to(CHECKOUT):
                raise Problem("请使用独立的个人数据目录。")
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    @property
    def songs(self):
        return self.data / "原始歌曲"

    @property
    def voices(self):
        return self.data / "音色库"

    @property
    def results(self):
        return self.data / "转换作品"

    @property
    def cache(self):
        return self.data / "临时缓存"

    @property
    def binding(self):
        return self.data / "private-repository.json"

    @property
    def python(self):
        return self.engine / ".venv/bin/python"

    def missing(self):
        checks = {
            "FFmpeg": tool("ffmpeg"),
            "audio-separator": tool("audio-separator"),
            "UVR KARA 2": (self.separator / MODEL).is_file(),
            "YingMusic": (self.engine / "my_inference.py").is_file() and self.python.is_file(),
            "YingMusic 权重": (self.engine / "models/YingMusic-SVC-full.pt").is_file(),
            "Whisper": all(
                (self.models / "whisper" / name).is_file()
                for name in ("config.json", "preprocessor_config.json", "model.safetensors")
            ),
            "BigVGAN": all(
                (self.models / "bigvgan" / name).is_file() for name in ("config.json", "bigvgan_generator.pt")
            ),
            "RMVPE": (self.models / "rmvpe/rmvpe.pt").is_file(),
            "CAMPPlus": (self.models / "campplus/campplus_cn_common.bin").is_file(),
        }
        return [name for name, ok in checks.items() if not ok]


def safe_id(value, voice=False):
    if not isinstance(value, str) or not (CLIP_ID if voice else ITEM_ID).fullmatch(value):
        raise Problem("条目标识无效，请刷新页面。")
    return value


def clean_text(value, limit=48):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise Problem(f"请填写 1 至 {limit} 个字符。")
    if any(not c.isprintable() or c in "/\\" for c in value):
        raise Problem("名称中请不要使用路径或控制字符。")
    return value.strip()
