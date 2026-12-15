import hashlib
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from altvoice import audio
from altvoice.clip import pack
from altvoice.config import SR, Problem, Settings, tool
from altvoice.server import create_app, trash_work
from altvoice.store import Store
from altvoice.tasks import Cancelled, Runner, Task


class AudioTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = Settings(data=Path(folder.name))
        self.store = Store(self.settings, None)
        self.source = self.settings.data / "source.wav"
        self.dry = (np.sin(np.arange(20 * SR) * 0.08) * 0.2).astype("float32")
        sf.write(self.source, self.dry, SR)

    def test_manual_offset_is_not_shifted_earlier(self):
        clip, blob, offset = audio.clip_from(self.source, None, "歌手", "结尾", 16)
        self.assertEqual(offset, 16)
        self.assertEqual(clip["size"], 44 + 4 * SR * 2)
        self.assertEqual(audio.window(self.source, 20, 16), 16)
        self.assertEqual(clip["id"], hashlib.sha256(blob).hexdigest())
        with self.assertRaises(Problem):
            audio.window(self.source, 20, 18)

    def test_auto_avoids_silence(self):
        sf.write(self.source, np.r_[np.zeros(8 * SR), self.dry], SR)
        self.assertGreaterEqual(audio.window(self.source, 15), 7.9)
        sf.write(self.source, np.zeros(SR * 5), SR)
        with self.assertRaises(Problem):
            audio.clip_from(self.source, None, "歌手", "静音")

    def test_mix_length_stereo_and_headroom(self):
        bed = np.column_stack((self.dry, self.dry * 0.3))
        mixed = audio.remix(self.dry, self.dry[:-50] * 4, bed * 4)
        self.assertEqual(mixed.shape, (20 * SR, 2))
        self.assertLessEqual(abs(mixed).max(), 0.966)
        self.assertTrue(np.isfinite(mixed).all())
        with self.assertRaises(Problem):
            audio.remix(self.dry, self.dry[:-SR], bed)

    @unittest.skipUnless(tool("ffmpeg"), "requires FFmpeg")
    def test_import_reuse_and_cleanup(self):
        for kind in ("song", "voice", "voice"):
            result = audio.import_audio(
                self.store,
                self.source,
                {"kind": kind, "dry": True, "name": "歌手", "label": "一", "title": "曲目"},
                Task(kind),
            )
        self.assertTrue(result["reused"])
        self.assertEqual(len(self.store.rows("voice")), 1)
        self.assertEqual(len(self.store.rows("song")), 1)
        self.assertFalse(list(self.settings.cache.iterdir()))

    def test_cancel_before_persist(self):
        for kind in ("song", "voice"):
            task = Task(kind)

            def interrupted(*args):
                task.cancel()
                return 20

            with patch("altvoice.audio.decode", side_effect=interrupted), self.assertRaises(Cancelled):
                audio.import_audio(self.store, self.source, {"kind": kind, "dry": True, "title": "A"}, task)
            self.assertFalse(self.store.rows(kind))
            self.assertFalse(list(self.settings.cache.iterdir()))

    def test_one_at_a_time(self):
        runner = Runner()
        gate = threading.Event()

        def wait(task):
            gate.wait(3)
            task.check()

        job = runner.submit("preview", wait, cancelable=True)
        with self.assertRaises(Problem):
            runner.submit("full", wait)
        runner.cancel(job["id"])
        gate.set()
        runner.close()
        self.assertEqual(runner.status()["status"], "cancelled")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = Settings(data=Path(folder.name))
        self.store = Store(self.settings, None)
        self.client = TestClient(create_app(self.settings), base_url="http://127.0.0.1:7863")
        self.addCleanup(self.client.close)
        self.headers = {"x-altvoice": "1"}

    def test_health_and_state_without_github(self):
        with patch("altvoice.cloud.api") as remote:
            self.assertEqual(self.client.get("/api/health").json()["app"], "AltVoice")
            self.assertEqual(self.client.get("/api/state").json()["voices"], [])
            remote.assert_not_called()

    def test_cannot_write_without_confirmation(self):
        for action in ("release", "upload"):
            result = self.client.post("/api/library", json={"action": action}, headers=self.headers)
            self.assertEqual(result.status_code, 400)
        self.assertEqual(self.client.post("/api/library", json={"action": "sync"}).status_code, 403)

    def test_audio_ranges_and_validation(self):
        data = pack(b"\x12\x01" * SR * 4)
        key = hashlib.sha256(data).hexdigest()
        self.store.add_voice({"name": "A", "label": "B", "size": len(data), "id": key}, data)
        response = self.client.get("/media/voice/" + key, headers={"Range": "bytes=0-43"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, data[:44])
        self.store.media("voice", key).write_bytes(data[:-1] + b"\x02")
        self.assertEqual(self.client.get("/media/voice/" + key).status_code, 400)

    def test_local_files_outside_checkout(self):
        with self.assertRaises(Problem):
            Settings(data=Path(__file__).resolve().parent / "data")

    @patch("altvoice.server.subprocess.run")
    def test_trash_only_known_files_after_confirmation(self, run):
        key = "f" * 32
        self.store.put("work", {"id": key})
        output = self.store.media("result", key)
        output.parent.mkdir()
        output.touch()
        self.assertEqual(
            self.client.post("/api/works/" + key + "/trash", headers=self.headers).status_code, 400
        )
        extra = output.parent / "notes.txt"
        extra.touch()
        with self.assertRaises(Problem):
            trash_work(self.store, key)
        run.assert_not_called()
        extra.unlink()
        trash_work(self.store, key)
        run.assert_called_once_with(["/usr/bin/trash", str(output.parent)], check=True, timeout=20)
        self.assertEqual(self.store.rows("work"), [])
