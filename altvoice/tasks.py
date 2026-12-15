"""Single local job slot. Keep only the last status, not raw model output."""

import os
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from .config import Problem


class Cancelled(Problem):
    pass


class Task:
    def __init__(self, kind, cancelable=True):
        self.canceled = threading.Event()
        self.lock = threading.Lock()
        self.row = {
            "id": uuid.uuid4().hex,
            "kind": kind,
            "phase": "正在准备",
            "percent": 1,
            "started": time.time(),
            "status": "running",
            "cancelable": cancelable,
        }

    def snapshot(self):
        with self.lock:
            return self.row.copy()

    def cancel(self):
        with self.lock:
            if self.row["status"] == "running" and self.row["cancelable"]:
                self.canceled.set()
                self.row.update(phase="正在停止", cancelable=False)

    def check(self):
        if self.canceled.is_set():
            raise Cancelled("已取消")

    def stage(self, phase, progress):
        with self.lock:
            self.check()
            self.row.update(phase=phase, percent=progress)
            if progress >= 98:
                self.row["cancelable"] = False
        print(f"AltVoice · {phase}", flush=True)

    def run(self, command, message, timeout, cwd=None):
        self.check()
        env = {**os.environ, "PATH": f"{Path.home()}/.local/bin:{os.environ['PATH']}"}
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen(
                [str(p) for p in command],
                start_new_session=True,
                cwd=cwd,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    self.check()
                    if time.monotonic() >= deadline:
                        raise Problem("处理超时，请缩短音频后重试。")
                    self.canceled.wait(0.2)
                self.check()
                if process.returncode:
                    log.seek(max(0, log.tell() - 1800))
                    print(log.read().decode(errors="replace"), flush=True)
                    raise Problem(message)
            finally:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                        process.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                    except ProcessLookupError:
                        process.wait()


class Runner:
    def __init__(self):
        self.lock = threading.Lock()
        self.current = None
        self.thread = None
        self.history = deque(maxlen=24)

    def status(self, key=None):
        with self.lock:
            if self.current and (not key or self.current.row["id"] == key):
                return self.current.snapshot()
            return next((row for row in self.history if row["id"] == key), None)

    def submit(self, kind, operation, cancelable=False):
        with self.lock:
            if self.current and self.current.snapshot()["status"] == "running":
                raise Problem("已有任务在处理，请稍后再试。")
            if self.current:
                self.history.append(self.current.snapshot())
            task = Task(kind, cancelable)
            self.current = task
            self.thread = threading.Thread(target=self._work, args=(task, operation), daemon=False)
            self.thread.start()
            return task.snapshot()

    @staticmethod
    def _work(task, operation):
        try:
            result = operation(task)
            update = {"status": "done", "result": result, "phase": "完成", "percent": 100}
        except Cancelled:
            update = {"status": "cancelled", "phase": "已取消"}
        except Problem as error:
            update = {"status": "error", "phase": str(error)}
        except Exception as exc:  # noqa: BLE001 - release the job slot after a worker error
            import traceback

            traceback.print_exception(exc)
            update = {"status": "error", "phase": "操作未完成，请检查磁盘空间和本地环境后重试。"}
        with task.lock:
            task.row.update(**update, cancelable=False)

    def cancel(self, key):
        with self.lock:
            if self.current and key == self.current.row["id"]:
                self.current.cancel()

    def close(self):
        if self.current:
            self.current.cancel()
        if self.thread:
            self.thread.join()
