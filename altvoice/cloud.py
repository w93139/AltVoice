"""Read one private manifest and fetch exact blobs on demand via GitHub CLI."""

import base64
import binascii
import json
import os
import re
import subprocess
from urllib.parse import quote

from .clip import atomic_write, check_entry, validate
from .config import Problem, tool

REPO = "AltVoice-Voices"
META = """
query($name:String!, $ref:String!) {
  viewer {
    login id
    repository(name:$name) {
      id nameWithOwner visibility isFork isArchived viewerPermission
      ref(qualifiedName:$ref){target{oid}}
    }
  }
}"""
COMMIT = """
mutation($input:CreateCommitOnBranchInput!) {
  createCommitOnBranch(input:$input) { commit {oid} }
}"""


def api(path, body=None, raw=False):
    try:
        return _request(path, body, raw)
    except subprocess.TimeoutExpired:
        if body is not None and body.get("query") != META:
            raise Problem("上传超时，结果尚未确认，请刷新私库目录。") from None
        try:
            return _request(path, body, raw)
        except subprocess.TimeoutExpired:
            raise Problem("连接 GitHub 超时，请稍后重试。") from None


def _request(path, body, raw):
    gh = tool("gh")
    if not gh:
        raise Problem("请安装并登录 GitHub CLI，或继续使用本地音色。")
    command = [gh, "api", "--hostname", "github.com", path]
    if raw:
        command.extend(["-H", "Accept: application/vnd.github.raw+json"])
    if body is not None:
        command.extend(["--method", "POST", "--input", "-"])
    try:
        reply = subprocess.run(
            command,
            check=False,
            input=json.dumps(body).encode() if body is not None else b"",
            capture_output=True,
            timeout=60,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_PAGER": "cat"},
        )
        if reply.returncode:
            raise Problem("私库请求未完成，请检查 GitHub 登录、权限和网络后刷新。")
        if raw:
            return reply.stdout
        data = json.loads(reply.stdout)
        if not isinstance(data, dict) or data.get("errors"):
            raise Problem("GitHub 未确认此操作，请刷新目录后重试。")
        return data
    except (ValueError, OSError) as exc:
        raise Problem("暂时无法连接 GitHub。请检查网络和 GitHub CLI。") from exc


def identify(branch):
    viewer = (
        api("graphql", {"query": META, "variables": {"name": REPO, "ref": "refs/heads/" + branch}})
        .get("data", {})
        .get("viewer")
        or {}
    )
    repo = viewer.get("repository") or {}
    login = viewer.get("login", "")
    if (
        not re.fullmatch(r"[a-zA-Z0-9-]{1,39}", login)
        or repo.get("nameWithOwner") != f"{login}/{REPO}"
        or repo.get("visibility") != "PRIVATE"
        or repo.get("viewerPermission") != "ADMIN"
        or repo.get("isArchived") is not False
        or repo.get("isFork") is not False
        or not viewer.get("id")
        or not repo.get("id")
    ):
        raise Problem("仅允许连接当前账号拥有的独立私库 AltVoice-Voices。请检查可见性和权限。")
    oid = ((repo.get("ref") or {}).get("target") or {}).get("oid")
    if not isinstance(oid, str) or not re.fullmatch("[a-f0-9]{40}", oid):
        raise Problem("未找到私库分支，请先初始化音色目录。")
    return {"account": viewer["id"], "repository": repo["id"], "name": repo["nameWithOwner"]}, oid


def parse_catalog(raw):
    try:
        index = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise Problem("私库目录损坏，已停止同步。") from exc
    if (
        not isinstance(index, dict)
        or set(index) != {"version", "clips"}
        or index["version"] != 1
        or not isinstance(index["clips"], list)
    ):
        raise Problem("无法识别私库目录版本，已停止同步。")
    items = {}
    for entry in index["clips"]:
        record = check_entry(entry)
        if record["id"] in items:
            raise Problem("目录存在重复音色，已停止同步。")
        items[record["id"]] = record
    return items


def encode_catalog(items):
    return (
        json.dumps({"version": 1, "clips": list(items.values())}, ensure_ascii=False, indent=2) + "\n"
    ).encode()


class PrivateLibrary:
    # Never take the repository, branch or file path from the browser.
    branch = "main"

    def __init__(self, path):
        self.path = path

    def check(self, initial=False):
        identity, oid = identify(self.branch)
        if not initial:
            try:
                pinned = json.loads(self.path.read_bytes())
            except (ValueError, OSError) as exc:
                raise Problem("尚未绑定 GitHub 私库，本地功能仍可使用。") from exc
            if pinned != identity:
                raise Problem("GitHub 账号或仓库身份已变化，已停止同步。")
        return identity, oid

    @staticmethod
    def raw(identity, oid, file):
        return api(f"repos/{identity['name']}/contents/{quote(file)}?ref={oid}", raw=True)

    def snapshot(self, initial=False):
        identity, oid = self.check(initial)
        items = parse_catalog(self.raw(identity, oid, "manifest.json"))
        return identity, oid, items

    def bind(self):
        identity, _, _ = self.snapshot(initial=not self.path.exists())
        atomic_write(self.path, json.dumps(identity).encode())
        return identity["name"]

    def fetch(self, item, *, releasing=False):
        identity, oid, items = self.snapshot()
        if items.get(item["id"]) != item:
            raise Problem("私库目录已变化，请刷新后再操作。")
        # Contents API inline data can be empty above 1 MiB. A Git blob
        # returns Base64 independently of the repository content media type.
        root = "repos/" + identity["name"]
        key = item["id"]
        meta = api(f"{root}/contents/clips/{key}.wav?ref={oid}")
        sha = meta.get("sha")
        if (
            meta.get("type") != "file"
            or meta.get("size") != item["size"]
            or not isinstance(sha, str)
            or not re.fullmatch("[0-9a-f]{40}", sha)
        ):
            raise Problem("文件与私库目录不一致，请检查远端副本。")
        record = api(f"{root}/git/blobs/{sha}")
        if (
            record.get("encoding") != "base64"
            or record.get("size") != item["size"]
            or not isinstance(record.get("content"), str)
        ):
            raise Problem("私库文件内容异常，未写入音色库。")
        try:
            blob = base64.b64decode("".join(record["content"].split()), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise Problem("音色内容不完整，请重新下载。") from exc
        validate(item, blob)
        if releasing and self.check() != (identity, oid):
            raise Problem("私库内容已变化，保留本机文件，请刷新后再试。")
        return blob

    def publish(self, item, blob):
        validate(item, blob)
        identity, oid, entries = self.snapshot()
        if item["id"] in entries:
            if entries[item["id"]] != item:
                raise Problem("远端已有同一片段，但名称不同，请刷新后核对。")
            self.fetch(item)
            return entries
        entries[item["id"]] = item
        files = {"manifest.json": encode_catalog(entries), f"clips/{item['id']}.wav": blob}
        # GitHub rejects the entire commit if the reference advanced in the meantime.
        payload = {
            "branch": {"repositoryNameWithOwner": identity["name"], "branchName": self.branch},
            "expectedHeadOid": oid,
            "message": {"headline": "Add private reference clip"},
            "fileChanges": {
                "additions": [
                    {"path": key, "contents": base64.b64encode(value).decode()}
                    for key, value in files.items()
                ]
            },
        }
        if self.check() != (identity, oid):
            raise Problem("音色目录刚刚更新，请刷新后重试。")
        result = api("graphql", {"query": COMMIT, "variables": {"input": payload}})
        if not (((result.get("data") or {}).get("createCommitOnBranch") or {}).get("commit") or {}).get(
            "oid"
        ):
            raise Problem("未能确认私库写入，原件仍保留在本机。")
        return entries
