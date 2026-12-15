import base64
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from altvoice import cloud
from altvoice.clip import MAX_CLIP, pack, validate
from altvoice.config import SR, Problem, Settings
from altvoice.store import Store


def fixture():
    data = pack(b"\x00\x10" * SR * 15)
    return {
        "id": hashlib.sha256(data).hexdigest(),
        "name": "音色",
        "label": "片段 1",
        "size": len(data),
    }, data


def account(**kwargs):
    repo = {
        "id": "repo-A",
        "nameWithOwner": "example/AltVoice-Voices",
        "visibility": "PRIVATE",
        "isArchived": False,
        "isFork": False,
        "viewerPermission": "ADMIN",
        "ref": {"target": {"oid": "a" * 40}},
        **kwargs,
    }
    return {"data": {"viewer": {"id": "user", "login": "example", "repository": repo}}}


class StorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = Settings(data=Path(folder.name))
        self.cloud = Mock()
        self.store = Store(self.settings, self.cloud)
        self.entry, self.wav = fixture()
        self.key = self.entry["id"]
        self.path = self.store.media("voice", self.key)

    def test_metadata_only_then_download_on_demand(self):
        self.cloud.snapshot.return_value = (None, None, {self.key: self.entry})
        self.store.sync()
        self.assertFalse(self.store.voices()[0]["local"])
        self.assertFalse(self.path.exists())
        self.cloud.fetch.assert_not_called()
        self.cloud.fetch.return_value = self.wav
        self.store.get_voice(self.key)
        self.assertEqual(self.path.read_bytes(), self.wav)
        reopened = Store(self.settings, self.cloud)
        reopened.get_voice(self.key)
        self.cloud.fetch.assert_called_once()
        reopened.release(self.key)
        self.assertFalse(self.path.exists())
        self.assertTrue(reopened.voices()[0]["cloud"])
        self.cloud.fetch.assert_called_with(self.entry, releasing=True)

    def test_unpublished_clip_is_protected_and_deduplicated(self):
        self.store.add_voice(self.entry, self.wav)
        self.store.add_voice({**self.entry, "name": "重复"}, self.wav)
        with self.assertRaises(Problem):
            self.store.release(self.key)
        self.assertEqual(len(self.store.voices()), 1)
        self.assertEqual(self.store.voices()[0]["name"], self.entry["name"])
        self.assertTrue(self.path.exists())
        self.cloud.fetch.assert_not_called()

    def test_store_retains_file_and_index_on_remote_failure(self):
        self.store.add_voice(self.entry, self.wav)
        self.store.sync({self.key: self.entry})
        self.cloud.snapshot.side_effect = Problem("网络中断")
        self.cloud.fetch.side_effect = Problem("远端变化")
        with self.assertRaises(Problem):
            self.store.sync()
        with self.assertRaises(Problem):
            self.store.release(self.key)
        self.assertEqual(self.store.catalog()[self.key], self.entry)
        self.assertEqual(self.path.read_bytes(), self.wav)

    def test_different_name_same_hash_can_repair_damaged_bytes(self):
        remote = {**self.entry, "name": "另一个名称"}
        self.store.add_voice(self.entry, self.wav)
        self.store.sync({self.key: remote})
        self.path.write_bytes(self.wav[:-1] + b"\0")
        self.cloud.fetch.return_value = self.wav
        self.store.get_voice(self.key)
        self.cloud.fetch.assert_called_with(remote)
        self.assertEqual(self.path.read_bytes(), self.wav)
        self.assertEqual(self.store.one("voice", self.key), self.entry)
        with self.assertRaises(Problem):
            self.store.release(self.key)

    def test_clip_canonical_format(self):
        self.assertEqual(len(self.wav), MAX_CLIP)
        validate(self.entry, self.wav)
        damaged = b"FAKE" + self.wav[4:]
        with self.assertRaises(Problem):
            validate({**self.entry, "id": hashlib.sha256(damaged).hexdigest()}, damaged)
        with self.assertRaises(Problem):
            validate(self.entry, self.wav[:-1] + b"\xff")

    def test_invalid_manifests_are_rejected(self):
        for raw in (
            b"{",
            b"{}",
            b'{"version":2,"clips":[]}',
            b'{"version":1,"clips":[null]}',
            json.dumps({"version": 1, "clips": [self.entry, self.entry]}),
            json.dumps({"version": 1, "clips": [{**self.entry, "id": "../test"}]}),
        ):
            with self.assertRaises(Problem):
                cloud.parse_catalog(raw)


class CloudTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.library = cloud.PrivateLibrary(Path(folder.name) / "binding.json")
        self.entry, self.wav = fixture()

    @patch("altvoice.cloud.api")
    def test_pin_and_refuse_public_recreated_fork_or_renamed_repo(self, api):
        api.side_effect = [account(), cloud.encode_catalog({})]
        self.library.bind()
        for changes in (
            {"visibility": "PUBLIC"},
            {"id": "repo-B"},
            {"isFork": True},
            {"viewerPermission": "READ"},
            {"isArchived": True},
            {"nameWithOwner": "example/AltVoice"},
        ):
            api.side_effect = [account(**changes)]
            with self.assertRaises(Problem):
                self.library.publish(self.entry, self.wav)

    @patch("altvoice.cloud.api")
    def test_commit_is_atomic_and_has_only_clip_and_index(self, api):
        api.side_effect = [
            account(),
            cloud.encode_catalog({}),
            account(),
            cloud.encode_catalog({}),
            account(),
            {"data": {"createCommitOnBranch": {"commit": {"oid": "b" * 40}}}},
        ]
        self.library.bind()
        self.library.publish(self.entry, self.wav)
        payload = api.call_args.args[1]["variables"]["input"]
        self.assertEqual(payload["expectedHeadOid"], "a" * 40)
        self.assertEqual(payload["branch"]["repositoryNameWithOwner"], "example/AltVoice-Voices")
        files = payload["fileChanges"]["additions"]
        self.assertEqual([f["path"] for f in files], ["manifest.json", "clips/" + self.entry["id"] + ".wav"])
        self.assertEqual(base64.b64decode(files[1]["contents"]), self.wav)

    @patch("altvoice.cloud.api")
    def test_release_requires_unchanged_head_and_account(self, api):
        index = cloud.encode_catalog({self.entry["id"]: self.entry})
        api.side_effect = [account(), index]
        self.library.bind()
        other_user = account()
        other_user["data"]["viewer"]["id"] = "different-user"
        for final in (
            other_user,
            account(id="new"),
            account(ref={"target": {"oid": "b" * 40}}),
            account(visibility="PUBLIC"),
        ):
            api.side_effect = [
                account(),
                index,
                {"type": "file", "size": len(self.wav), "sha": "b" * 40},
                {"encoding": "base64", "size": len(self.wav), "content": base64.b64encode(self.wav).decode()},
                final,
            ]
            with self.assertRaises(Problem):
                self.library.fetch(self.entry, releasing=True)

    @patch("altvoice.cloud._request")
    def test_timeout_retry_reads_only(self, request):
        timeout = subprocess.TimeoutExpired("gh", 30)
        request.side_effect = [timeout, 42, timeout]
        self.assertEqual(cloud.api("read"), 42)
        with self.assertRaises(Problem):
            cloud.api("graphql", {"query": cloud.COMMIT})
        self.assertEqual(request.call_count, 3)
