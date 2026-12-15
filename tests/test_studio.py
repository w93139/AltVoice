import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from altvoice import audio, cache
from altvoice.config import MODEL, SR, Problem, Settings
from altvoice.server import clear_interrupted, create_app
from altvoice.store import Store
from altvoice.tasks import Runner


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = Settings(data=self.root / "data", separator=self.root)
        self.store = Store(self.cfg, Mock())
        self.src = self.root / "source.wav"
        x = np.sin(np.arange(SR * 4) * 0.03) * 0.1
        self.data = np.column_stack((x, x))
        sf.write(self.src, self.data, SR)
        self.entry, self.blob, _ = audio.clip_from(self.src, None, "歌手", "主歌")
        self.key = self.entry["id"]
        self.store.add_voice(self.entry, self.blob)

    def test_marked_cache_only(self):
        note = self.cfg.cache / "work-notes"
        note.mkdir()
        source = self.cfg.cache / "source-demo.wav"
        source.touch()
        foreign = self.cfg.cache / ("altvoice-" + "5" * 32)
        foreign.mkdir()
        (foreign / cache.MARKER).write_text("wrong")
        marked = cache.create(self.cfg)
        (marked / "data").touch()
        clear_interrupted(self.cfg)
        self.assertTrue(source.is_file() and note.is_dir() and foreign.is_dir())
        self.assertFalse(marked.exists())

    @patch("altvoice.audio.tool", return_value="audio-separator")
    def test_truncated_or_mono_stems(self, tool):
        (self.root / MODEL).touch()
        stems = self.root / "stems"
        stems.mkdir()
        for bad in (self.data[:-1], self.data[:, 0], self.data[:0]):
            for label in ("Vocals", "Instrumental"):
                sf.write(stems / f"audio_({label})_1.wav", bad, SR)
            with self.assertRaises(Problem):
                audio.separate(self.cfg, self.src, stems, Mock())

    def test_voice_identity_unchanged_by_local_preferences(self):
        self.store.preference(self.key, "新名字", "副歌", True)
        self.store.add_voice({**self.entry, "name": "重复"}, self.blob)
        self.assertEqual(self.store.one("voice", self.key), self.entry)
        self.store.cloud.publish.return_value = {self.key: self.entry}
        self.store.upload(self.key)
        self.store.cloud.publish.assert_called_once_with(self.entry, self.blob)
        self.store.cloud.fetch.return_value = self.blob
        self.store.release(self.key)
        self.assertTrue(self.store.voices()[0]["favorite"])
        self.store.get_voice(self.key)
        self.assertEqual(self.store.voices()[0]["alias"], "新名字")

    @patch("altvoice.store.subprocess.run")
    def test_trash_voice_conflict_and_restore(self, run):
        self.store.sync({self.key: {**self.entry, "name": "其他"}})
        with self.assertRaises(Problem):
            self.store.trash_voice(self.key)
        run.assert_not_called()
        self.store.sync({})
        run.side_effect = subprocess.CalledProcessError(1, "trash")
        with self.assertRaises(Problem):
            self.store.trash_voice(self.key)
        self.assertEqual(self.store.one("voice", self.key), self.entry)
        run.side_effect = None
        self.store.trash_voice(self.key)
        self.assertEqual(self.store.voices(), [])
        self.store.recover_voices()
        self.assertEqual(self.store.voices()[0]["id"], self.key)

    def test_valid_export_recovered_after_interruption(self):
        work = {
            "id": "a" * 32,
            "title": "歌曲",
            "song_id": "b" * 32,
            "voice_id": self.key,
            "mode": "full",
            "label": "副歌",
            "name": "歌手",
            "seconds": 4,
            "elapsed": 60,
            "created": 10000,
            "start": 0,
        }
        folder = self.cfg.results / work["id"]
        folder.mkdir()
        (folder / "work.json").write_text(json.dumps(work))
        sf.write(folder / "original.wav", self.data, SR)
        sf.write(folder / "result.wav", self.data[:-1], SR)
        self.store.recover_works()
        self.assertFalse(self.store.rows("work"))
        sf.write(folder / "result.wav", self.data, SR)
        self.store.recover_works()
        self.assertEqual(self.store.rows("work"), [work])

    def test_waveform_and_confirmations(self):
        key = "c" * 32
        sf.write(self.store.media("song", key), self.data, SR)
        with TestClient(
            create_app(self.cfg), base_url="http://127.0.0.1:7863", headers={"x-altvoice": "1"}
        ) as client:
            result = client.get("/api/wave/" + key).json()
            self.assertLessEqual(len(result), 960)
            self.assertEqual(max(result), 100)
            self.assertEqual(client.post("/api/cleanup").status_code, 400)
            self.assertEqual(
                client.post("/api/library", json={"action": "trashVoice", "key": self.key}).status_code, 400
            )
            self.assertGreater(client.get("/api/storage").json()["songs"], 0)
            self.assertEqual(client.post("/api/folder/other").status_code, 422)

    def test_job_restore_by_id(self):
        runner = Runner()
        a = runner.submit("song", lambda task: "song")
        runner.close()
        runner.submit("voice", lambda task: "voice")
        runner.close()
        self.assertEqual(runner.status(a["id"])["result"], "song")
        self.assertEqual(runner.status()["result"], "voice")
        self.assertIsNone(runner.status("expired"))
