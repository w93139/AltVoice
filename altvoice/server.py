"""Loopback-only HTTP interface for the local workspace."""

import re
import subprocess
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import VERSION, audio, cache
from .clip import local_bytes
from .cloud import PrivateLibrary
from .config import MAX_UPLOAD, Problem, Settings, clean_text
from .store import Store
from .tasks import Runner


class Conversion(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    song: str
    voice: str
    mode: Literal["preview", "full"]
    start: float | None = Field(default=None, ge=0)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["sync", "upload", "release", "download", "trashVoice"]
    key: str = ""
    confirmed: bool = False


class Preference(BaseModel):
    name: str
    label: str
    favorite: bool


def trash_work(store, key):
    store.one("work", key)
    folder = store.media("result", key).parent
    if (
        not folder.is_dir()
        or folder.is_symlink()
        or folder.resolve().parent != store.settings.results.resolve()
    ):
        raise Problem("未找到作品文件夹，请检查本机文件。")
    if any(
        p.name not in ("original.wav", "result.wav", ".DS_Store", "work.json")
        or not p.is_file()
        or p.is_symlink()
        for p in folder.iterdir()
    ):
        raise Problem("作品目录中有其他文件，已保留全部内容。")
    try:
        subprocess.run(["/usr/bin/trash", str(folder)], check=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem("无法移到废纸篓，请检查本机权限或 macOS 版本。") from exc
    store.delete("work", key)


def create_app(settings: Settings):
    store = Store(settings, PrivateLibrary(settings.binding))
    runner = Runner()
    upload_lock = threading.Lock()
    static = Path(__file__).parent / "static"

    @asynccontextmanager
    async def lifespan(app):
        store.recover_voices()
        store.recover_works()
        yield
        runner.close()

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def local_only(request, call_next):
        host = request.headers.get("host")
        site = request.headers.get("sec-fetch-site", "none")
        if (
            host != f"127.0.0.1:{settings.port}"
            or site not in ("same-origin", "none")
            or request.headers.get("origin", f"http://{host}") != f"http://{host}"
            or (request.method not in ("GET", "HEAD") and request.headers.get("x-altvoice") != "1")
        ):
            return JSONResponse({"detail": "仅支持本机访问"}, status_code=403)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; media-src 'self' blob:; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Referrer-Policy": "no-referrer",
            }
        )
        return response

    @app.exception_handler(Problem)
    async def problem(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/")
    def index():
        return FileResponse(static / "index.html")

    @app.get("/api/health")
    def health():
        return {"app": "AltVoice", "version": VERSION}

    @app.get("/api/state")
    def state():
        return {
            "version": VERSION,
            "missing": settings.missing(),
            "bound": settings.binding.is_file(),
            "voices": store.voices(),
            "songs": store.rows("song"),
            "works": sorted(store.rows("work"), key=lambda w: w["created"], reverse=True),
            "job": runner.status(),
        }

    @app.get("/api/job")
    def job(key: str | None = None):
        return runner.status(key)

    @app.get("/api/wave/{key}")
    def wave(key: str):
        path = store.media("song", key)
        if not path.is_file() or path.is_symlink():
            raise Problem("原曲已移动，请重新导入。")
        return audio.waveform(path)

    @app.get("/api/storage")
    def storage():
        return cache.storage(settings)

    @app.post("/api/folder/{kind}")
    def open_folder(kind: Literal["data", "songs", "voices", "results", "cache"]):
        subprocess.run(["/usr/bin/open", str(getattr(settings, kind))], check=True, timeout=10)
        return {"opened": True}

    @app.post("/api/cleanup")
    def cleanup(confirmed: bool = False):
        if not confirmed:
            raise Problem("请确认清理。")

        def run(task):
            if not upload_lock.acquire(blocking=False):
                raise Problem("正在导入音频，请稍后再试。")
            try:
                clear_interrupted(settings)
            finally:
                upload_lock.release()
            return cache.storage(settings)

        return runner.submit("cleanup", run)

    @app.post("/api/preference/{key}")
    def preference(key: str, data: Preference):
        return runner.submit(
            "preference", lambda task: store.preference(key, data.name, data.label, data.favorite)
        )

    @app.post("/api/cancel/{key}")
    def cancel(key: str):
        runner.cancel(key)
        return runner.status()

    @app.post("/api/import")
    async def receive(
        request: Request,
        kind: Literal["song", "voice"],
        title: str = "",
        name: str = "",
        label: str = "",
        dry: bool = False,
        start: float | None = None,
    ):
        if kind == "voice":
            name, label = clean_text(name), clean_text(label)
        else:
            title = clean_text(title, 150)
        options = {"kind": kind, "title": title, "name": name, "label": label, "dry": dry, "start": start}
        if not upload_lock.acquire(blocking=False):
            raise Problem("正在整理本地文件，请稍后再试。")
        try:
            area = cache.create(settings)
        except BaseException:
            upload_lock.release()
            raise
        path = area / "incoming"
        try:
            with path.open("xb") as temp:
                async for chunk in request.stream():
                    if temp.tell() + len(chunk) > MAX_UPLOAD:
                        raise Problem("文件太大，请选择小于 250 MB 的音频。")
                    temp.write(chunk)
                if temp.tell() == 0:
                    raise Problem("文件为空。")
        except BaseException:
            upload_lock.release()
            cache.discard(area)
            raise

        def ingest(task):
            try:
                return audio.import_audio(store, path, options, task)
            finally:
                cache.discard(area)

        try:
            return runner.submit(kind, ingest, cancelable=True)
        except Exception:
            cache.discard(area)
            raise
        finally:
            upload_lock.release()

    @app.post("/api/convert")
    def convert(options: Conversion):
        store.one("song", options.song)
        if options.voice not in {v["id"] for v in store.voices()}:
            raise Problem("请选择音色。")
        return runner.submit(
            options.mode,
            lambda task: audio.convert(store, options.song, options.voice, options.mode, options.start, task),
            cancelable=True,
        )

    @app.post("/api/library")
    def library(options: Action):
        if options.action in ("upload", "release", "trashVoice") and not options.confirmed:
            raise Problem("请先确认此操作。")

        def operate(task):
            if options.action == "sync":
                task.stage("刷新私库目录", 20)
                return {"count": store.sync()}
            if options.action == "download":
                task.stage("下载并校验音色", 30)
                return store.get_voice(options.key)
            if options.action == "upload":
                task.stage("保存到私有仓库", 25)
                store.upload(options.key)
            if options.action == "release":
                task.stage("核对私库副本", 30)
                store.release(options.key)
            if options.action == "trashVoice":
                store.trash_voice(options.key)
            return {"id": options.key}

        return runner.submit(options.action, operate)

    @app.post("/api/works/{key}/trash")
    def remove_work(key: str, confirmed: bool = False):
        if not confirmed:
            raise Problem("请先确认移除作品。")
        return runner.submit("trash", lambda task: trash_work(store, key))

    @app.get("/media/{kind}/{key}")
    def media(kind: str, key: str, export: bool = False):
        path = store.media(kind, key)
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(settings.data.resolve())
        ):
            raise Problem("此音频当前不在本机。")
        if kind == "voice":
            local_bytes(settings.voices, store.one("voice", key))
        name = None
        if export:
            if kind != "result":
                raise Problem("仅支持导出作品。")
            row = store.one("work", key)
            part = "试听" if row["mode"] == "preview" else "整曲"
            title = re.sub(r'[\\/:*?"<>|]', "_", row["title"])[:42]
            singer = re.sub(r'[\\/:*?"<>|]', "_", row["name"])[:22]
            label = re.sub(r'[\\/:*?"<>|]', "_", row["label"])[:14]
            if row["mode"] == "preview":
                part += f"-{row['start']:g}s"
            name = f"{title[:24]} - {singer[:14]} - {label} ({part}) {key[:6]}.wav"
        return FileResponse(path, media_type="audio/wav", filename=name)

    app.mount("/static", StaticFiles(directory=static), name="static")
    return app


def clear_interrupted(settings):
    for path in settings.cache.iterdir():
        cache.discard(path)
