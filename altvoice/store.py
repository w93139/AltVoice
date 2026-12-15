"""Small local index. WAV files live alongside the database, never inside Git."""

import json
import sqlite3
import time
from contextlib import contextmanager

from .clip import atomic_write, local_bytes, validate
from .config import Problem, safe_id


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
        local = {row["id"]: row for row in self.rows("voice")}
        result = []
        for key in dict.fromkeys([*local, *remote]):
            row = local.get(key, remote.get(key))
            path = self.media("voice", key)
            ready = path.is_file() and not path.is_symlink() and path.stat().st_size == row["size"]
            result.append(
                {
                    **row,
                    "local": ready,
                    "cloud": remote.get(key) == row,
                    "conflict": key in remote and remote[key] != row,
                    "seconds": (row["size"] - 44) / 88200,
                }
            )
        return result

    def add_voice(self, entry, data):
        path = self.media("voice", entry["id"])
        validate(entry, data)
        for item in self.voices():
            if item["id"] == entry["id"]:
                entry = {field: item[field] for field in entry}
                break
        atomic_write(path, data)
        self.put("voice", entry)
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
