"""Audio preparation, separation, local inference and conservative stereo mix."""

import hashlib
import json
import math
import shutil
import time
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf

from .cache import workspace
from .clip import pack
from .config import MAX_TRACK_SECONDS, MODEL, SR, Problem, clean_text, tool


def decode(source, dest, task):
    ffmpeg = tool("ffmpeg")
    if not ffmpeg:
        raise Problem("未找到 FFmpeg。")
    # Only accept local audio containers. Do not resolve playlists or network URLs.
    task.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "wav,mp3,flac,mov,mp4,m4a,3gp,3g2,mj2,ogg,aac,aiff,matroska,webm",
            "-i",
            source,
            "-map",
            "0:a:0",
            "-vn",
            "-map_metadata",
            "-1",
            "-t",
            str(MAX_TRACK_SECONDS + 1),
            "-ac",
            "2",
            "-ar",
            str(SR),
            "-c:a",
            "pcm_s16le",
            dest,
        ],
        "无法识别音频，请使用未加密的 WAV、MP3、FLAC 或 M4A。",
        timeout=180,
    )
    duration = sf.info(dest).duration
    if not 3 <= duration <= MAX_TRACK_SECONDS:
        raise Problem("请选择 3 秒到 12 分钟的音频。")
    return duration


def separate(settings, source, folder, task):
    separator = tool("audio-separator")
    if not separator or not (settings.separator / MODEL).is_file():
        raise Problem("未找到 UVR KARA 2 模型或 audio-separator。")
    folder.mkdir(exist_ok=True)
    task.run(
        [
            separator,
            source,
            "--model_filename",
            MODEL,
            "--model_file_dir",
            settings.separator,
            "--output_dir",
            folder,
            "--output_format",
            "WAV",
        ],
        "人声分离失败，请检查 UVR 模型和音频格式。",
        timeout=1800,
    )
    source_info = sf.info(source)
    stems = []
    for label in ("Vocals", "Instrumental"):
        match = list(folder.glob(f"*_({label})_*.wav"))
        if len(match) != 1:
            raise Problem("没有取得匹配的人声与伴奏，请检查分离器版本。")
        info = sf.info(match[0])
        if (
            info.samplerate != SR
            or info.channels != source_info.channels
            or not info.frames
            or info.frames != source_info.frames
        ):
            raise Problem("分离音轨与原曲长度或声道不符，请重新导入或更换音源。")
        stems.append(match[0])
    return stems


def levels(path, frame=4410):
    values = []
    with sf.SoundFile(path) as track:
        for block in track.blocks(blocksize=frame * 100, dtype="float32", always_2d=True):
            mono = block.mean(axis=1)
            frames = np.pad(mono, (0, -len(mono) % frame)).reshape(-1, frame)
            values.extend(np.sqrt(np.mean(frames * frames, axis=1)))
    return np.array(values)


def waveform(path):
    frames = sf.info(path).frames
    energy = levels(path, max(1, math.ceil(frames / 960)))
    if not len(energy):
        raise Problem("无法读取波形。")
    return np.round(100 * np.sqrt(energy / max(0.001, float(energy.max())))).astype(int).tolist()


def window(voice, length, start=None, backing=None):
    duration = sf.info(voice).duration
    if start is not None:
        if not math.isfinite(start) or start < 0 or start > duration - 3:
            raise Problem("起点后至少需要保留 3 秒音频。")
        return start
    energy = levels(voice)
    if not len(energy) or energy.max() < 0.001:
        raise Problem("没有检测到有效人声，请换一段参考或检查原曲。")
    if duration <= length:
        return 0.0
    active = energy > max(0.001, np.percentile(energy, 95) * 0.12)
    weight = active.astype(float) + 0.25 * np.minimum(energy / max(0.001, np.percentile(energy, 80)), 1)
    if backing:
        bg = levels(backing)
        n = min(len(bg), len(weight))
        weight[:n] += 0.45 * energy[:n] / (energy[:n] + bg[:n] + 1e-5)
    count = int(length * 10)
    score = np.convolve(weight, np.ones(count), mode="valid")
    # Prefer quiet boundaries if two windows have similar vocal coverage.
    score -= (weight[: len(score)] + weight[count - 1 :]) * 0.8
    return min(float(score.argmax()) / 10, duration - length)


def samples(path, start=0, seconds=None, mono=False):
    frames = round(seconds * SR) if seconds is not None else -1
    audio, rate = sf.read(path, start=round(start * SR), frames=frames, dtype="float32", always_2d=True)
    if not len(audio) or rate != SR or not np.isfinite(audio).all():
        raise Problem("音频内容异常，请重新导入。")
    return audio.mean(axis=1) if mono else audio


def clip_from(voice, backing, name, label, start=None):
    offset = window(voice, 15, start, backing)
    mono = samples(voice, offset, 15, True)
    if np.std(mono) < 0.001:
        raise Problem("选中的片段过于安静，请调整起点。")
    mono *= min(4.0, 0.89 / np.max(np.abs(mono)))
    fade = np.linspace(0, 1, 220)
    mono[:220] *= fade
    mono[-220:] *= fade[::-1]
    data = pack(np.round(mono * 32767).astype("<i2").tobytes())
    entry = {
        "id": hashlib.sha256(data).hexdigest(),
        "name": clean_text(name),
        "label": clean_text(label),
        "size": len(data),
    }
    return entry, data, offset


def import_audio(store, source, options, task):
    settings = store.settings
    with workspace(settings) as work:
        raw = work / "source.wav"
        task.stage("读取音频", 8)
        duration = decode(source, raw, task)
        if options["kind"] == "song":
            key = uuid.uuid4().hex
            song = {"id": key, "title": clean_text(options["title"], 150), "seconds": duration}
            task.stage("保存原曲", 98)
            raw.replace(store.media("song", key))
            store.put("song", song)
            return song
        voice, backing = raw, None
        if not options["dry"]:
            task.stage("分离参考人声", 30)
            voice, backing = separate(settings, raw, Path(work) / "stems", task)
        task.stage("选择参考片段", 82)
        entry, data, start = clip_from(
            voice, backing, options["name"], options["label"], options.get("start")
        )
        task.stage("保存音色", 98)
        reused = any(row["id"] == entry["id"] for row in store.voices())
        return {**store.add_voice(entry, data), "start": start, "reused": reused}


def vocal_rms(signal):
    block = SR // 10
    short = signal[: len(signal) // block * block].reshape(-1, block)
    rms = np.sqrt(np.mean(short * short, axis=1))
    if not len(rms) or np.max(rms) < 1e-4:
        raise Problem("这段音频没有清晰人声，请调整片段。")
    return float(np.sqrt(np.mean(rms[rms > rms.max() * 0.08] ** 2)))


def remix(dry, converted, bed):
    if abs(len(converted) - len(dry)) > SR // 8 or abs(len(bed) - len(dry)) > SR // 8:
        raise Problem("换声轨与原曲时长不匹配，已停止导出。")
    gain = np.clip(vocal_rms(dry) / vocal_rms(converted), 0.25, 4.0)
    voice = np.pad(converted[: len(dry)], (0, max(0, len(dry) - len(converted))))
    # Suppress hallucinated singing in instrumental breaks, with a soft envelope.
    size = SR // 20
    peak = np.max(np.abs(np.pad(dry, (0, -len(dry) % size)).reshape(-1, size)), axis=1)
    envelope = np.convolve(
        np.clip(peak / max(0.001, peak.max() * 0.02), 0, 1), [0.1, 0.2, 0.4, 0.2, 0.1], mode="same"
    )
    voice *= np.interp(np.arange(len(dry), dtype="float32") / size, np.arange(len(peak)) + 0.5, envelope)
    mixed = np.pad(bed[: len(dry)], ((0, max(0, len(dry) - len(bed))), (0, 0)))
    mixed += (voice * gain)[:, None]
    mixed *= min(1.0, 0.965 / max(1e-6, float(np.max(np.abs(mixed)))))
    return mixed


def convert(store, song_id, voice_id, mode, start, task):
    settings = store.settings
    missing = settings.missing()
    if missing:
        raise Problem("请检查运行环境，缺少 " + "、".join(missing))
    begin = time.monotonic()
    song = store.one("song", song_id)
    source = store.media("song", song_id)
    if not source.is_file():
        raise Problem("原始歌曲文件已移动，请重新导入。")
    task.stage("准备目标音色", 4)
    target = store.get_voice(voice_id)
    prefs = store.preferences().get(voice_id, {})
    with workspace(settings) as work:
        task.stage("分离原唱与伴奏", 15)
        vocal, bed = separate(settings, source, work / "stems", task)
        preview = mode == "preview"
        offset = window(vocal, 20, start, bed) if preview else 0
        length = 20 if preview else None
        dry = samples(vocal, offset, length, True)
        vocal_rms(dry)
        sf.write(work / "dry.wav", dry, SR)
        task.stage("转换人声", 45)
        task.run(
            [
                settings.python,
                "-B",
                Path(__file__).with_name("worker.py"),
                settings.engine,
                settings.models,
                work / "dry.wav",
                store.media("voice", voice_id),
                work,
            ],
            "YingMusic 换声失败，请检查模型和可用内存，或先生成试听。",
            cwd=work,
            timeout=10800,
        )
        task.stage("回混伴奏", 90)
        converted = samples(work / "converted.wav", mono=True)
        mixed = remix(dry, converted, samples(bed, offset, length))
        row = {
            "id": uuid.uuid4().hex,
            "song_id": song_id,
            "title": song["title"],
            "voice_id": voice_id,
            "name": prefs.get("alias", target["name"]),
            "label": prefs.get("caption", target["label"]),
            "mode": mode,
            "start": round(offset, 3),
            "seconds": len(dry) / SR,
            "created": time.time(),
            "elapsed": round(time.monotonic() - begin, 1),
        }
        export = work / "export"
        export.mkdir()
        if preview:
            sf.write(export / "original.wav", samples(source, offset, length), SR)
        else:
            # A hard link keeps the A/B reference without duplicating the original.
            try:
                (export / "original.wav").hardlink_to(source)
            except OSError:
                shutil.copyfile(source, export / "original.wav")
        sf.write(export / "result.wav", mixed, SR)
        (export / "work.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        task.stage("保存作品", 98)
        export.replace(settings.results / row["id"])
        store.put("work", row)
        return row
