"""Small local index. WAV files live alongside the database, never inside Git."""

import json
import sqlite3
import subprocess
import time
from contextlib import contextmanager

import soundfile as sf

from .clip import atomic_write, local_bytes, validate
from .config import ITEM_ID, SR, Problem, clean_text, safe_id


class Store:
    def __init__(self, settings, cloud):
        self.settings = settings
        self.cloud = cloud
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS entries (
                    kind TEXT, id TEXT, payload TEXT NOT NULL, created REAL NOT NULL,
                    PRIMARY KEY (kind,id)
                );
                CREATE TABLE IF NOT EXISTS remote (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL
                );
            """)

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.settings.data / "AltVoice.sqlite3", timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def put(self, kind, row):
        with self.db() as db:
            db.execute(
                """INSERT INTO entries VALUES (?,?,?,?)
                ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload""",
                (kind, row["id"], json.dumps(row, ensure_ascii=False), time.time()),
            )

    def delete(self, kind, key):
        with self.db() as db:
            db.execute("DELETE FROM entries WHERE kind=? AND id=?", (kind, key))

    def rows(self, kind):
        with self.db() as db:
            return [
                json.loads(record)
                for (record,) in db.execute(
                    "SELECT payload FROM entries WHERE kind=? ORDER BY created DESC", (kind,)
                )
            ]

    def one(self, kind, key):
        safe_id(key, kind == "voice")
        with self.db() as db:
            result = db.execute("SELECT payload FROM entries WHERE kind=? AND id=?", (kind, key)).fetchone()
        if not result:
            raise Problem("没有找到此条目，请刷新。")
        return json.loads(result[0])

    def media(self, kind, key):
        if kind == "voice":
            return self.settings.voices / (safe_id(key, True) + ".wav")
        if kind == "song":
            return self.settings.songs / (safe_id(key) + ".wav")
        if kind in ("original", "result"):
            return self.settings.results / safe_id(key) / (kind + ".wav")
        raise Problem("未知的媒体类型。")

    def catalog(self):
        with self.db() as db:
            return {key: json.loads(raw) for key, raw in db.execute("SELECT id, payload FROM remote")}

    def sync(self, catalog=None):
        if catalog is None:
            catalog = self.cloud.snapshot()[2]
        with self.db() as db:
            db.execute("DELETE FROM remote")
            db.executemany(
                "INSERT INTO remote VALUES(?,?)",
                [(key, json.dumps(value, ensure_ascii=False)) for key, value in catalog.items()],
            )
        return len(catalog)

    def voices(self):
        remote = self.catalog()
        prefs = self.preferences()
        local = {row["id"]: row for row in self.rows("voice")}
        result = []
        for key in dict.fromkeys([*local, *remote]):
            row = local.get(key, remote.get(key))
            path = self.media("voice", key)
            ready = path.is_file() and not path.is_symlink() and path.stat().st_size == row["size"]
            result.append(
                {
                    **row,
                    **prefs.get(key, {}),
                    "local": ready,
                    "cloud": remote.get(key) == row,
                    "conflict": key in remote and remote[key] != row,
                    "seconds": (row["size"] - 44) / 88200,
                }
            )
        return result

    def preferences(self):
        return {r["id"]: r for r in self.rows("preference")}

    def preference(self, key, name, label, favorite):
        safe_id(key, True)
        if not any(v["id"] == key for v in self.voices()):
            raise Problem("音色已移除，请刷新。")
        value = {"id": key, "alias": clean_text(name), "caption": clean_text(label), "favorite": favorite}
        self.put("preference", value)
        return value

    def trash_voice(self, key):
        entry = self.one("voice", key)
        if key in self.catalog():
            raise Problem("音色在私库中，请使用释放本机空间。")
        local_bytes(self.settings.voices, entry)
        path = self.media("voice", key)
        try:
            subprocess.run(["/usr/bin/trash", str(path)], check=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as exc:
            raise Problem("移到废纸篓失败，音色记录已保留。") from exc
        with self.db() as db:
            db.execute("UPDATE entries SET kind='trashed' WHERE kind='voice' AND id=?", (key,))

    def recover_voices(self):
        for row in self.rows("trashed"):
            try:
                local_bytes(self.settings.voices, row)
            except (Problem, OSError):
                continue
            with self.db() as db:
                db.execute(
                    "UPDATE OR IGNORE entries SET kind='voice' WHERE kind='trashed' AND id=?", (row["id"],)
                )

    def recover_works(self):
        """Re-index completed exports after interrupted database writes."""
        known = {w["id"] for w in self.rows("work")}
        for folder in self.settings.results.iterdir():
            if folder.name in known or not ITEM_ID.fullmatch(folder.name) or folder.is_symlink():
                continue
            files = [folder / name for name in ("work.json", "result.wav", "original.wav")]
            if any(p.is_symlink() or not p.is_file() for p in files):
                continue
            try:
                row = json.loads(files[0].read_bytes())
                if (
                    not isinstance(row, dict)
                    or row.get("id") != folder.name
                    or row.get("mode") not in ("preview", "full")
                ):
                    continue
                safe_id(row["song_id"])
                safe_id(row["voice_id"], True)
                for key in ("name", "label", "title"):
                    clean_text(row[key], 150)
                if not all(
                    type(row[key]) in (int, float) and 0 <= row[key] < 10**11
                    for key in ("start", "created", "elapsed", "seconds")
                ):
                    continue
                frames = round(row["seconds"] * SR)
                tracks = [sf.info(p) for p in files[1:]]
                if frames <= 0 or any(
                    info.samplerate != SR or info.frames != frames or info.channels != 2 for info in tracks
                ):
                    continue
                self.put("work", row)
            except (ValueError, KeyError, OSError, Problem, sf.LibsndfileError):
                continue

    def add_voice(self, entry, data):
        path = self.media("voice", entry["id"])
        validate(entry, data)
        for item in self.voices():
            if item["id"] == entry["id"]:
                entry = {field: item[field] for field in entry}
                break
        atomic_write(path, data)
        self.put("voice", entry)
        self.delete("trashed", entry["id"])
        return entry

    def get_voice(self, key):
        path = self.media("voice", key)
        remote = self.catalog().get(key)
        try:
            entry = self.one("voice", key)
        except Problem:
            entry = remote
        if not entry:
            raise Problem("没有找到此音色，请刷新音色目录。")
        if path.exists():
            try:
                local_bytes(self.settings.voices, entry)
                return entry
            except Problem:
                if not remote:
                    raise
        if not remote:
            raise Problem("本地原件不存在，且未找到私库副本。")
        self.add_voice(entry, self.cloud.fetch(remote))
        return entry

    def upload(self, key):
        entry = self.one("voice", key)
        data = local_bytes(self.settings.voices, entry)
        self.sync(self.cloud.publish(entry, data))

    def release(self, key):
        item = self.one("voice", key)
        if self.catalog().get(key) != item:
            raise Problem("这段音色只保存在本机，已阻止清理。")
        # A cached flag alone is insufficient. Check the exact remote blob first.
        data = self.cloud.fetch(item, releasing=True)
        if local_bytes(self.settings.voices, item) != data:
            raise Problem("副本校验不一致，已保留原件。")
        self.media("voice", key).unlink()
        self.delete("voice", key)
