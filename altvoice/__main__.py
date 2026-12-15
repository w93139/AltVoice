import argparse
import fcntl
import json
import os
import socket
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from .config import Settings
from .server import clear_interrupted, create_app


def running(url):
    try:
        with urllib.request.urlopen(url + "api/health", timeout=1) as response:
            return json.load(response).get("app") == "AltVoice"
    except (OSError, ValueError, AttributeError):
        return False


def open_when_ready(url):
    for _ in range(100):
        if running(url):
            webbrowser.open(url)
            return
        time.sleep(0.1)


def main():
    parser = argparse.ArgumentParser(description="AltVoice")
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--port", type=int, default=7863)
    args = parser.parse_args()
    os.umask(0o077)
    settings = Settings(port=args.port)
    url = f"http://127.0.0.1:{settings.port}/"
    with (settings.data / ".app.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if args.open and running(url):
                webbrowser.open(url)
                return
            raise SystemExit("已有实例正在使用此数据目录。") from None
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                listener.bind(("127.0.0.1", args.port))
            except OSError:
                raise SystemExit("端口已占用，请使用 --port 指定其他本机端口。") from None
            clear_interrupted(settings)
            if args.open:
                threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
            print(f"AltVoice  {url}", flush=True)
            config = uvicorn.Config(
                create_app(settings), host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False
            )
            uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    main()
