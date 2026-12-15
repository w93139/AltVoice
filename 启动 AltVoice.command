#!/bin/zsh
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
ENGINE="${ALTVOICE_ENGINE:-$HOME/Library/Application Support/CodexAudio/YingMusic-SVC}"
PYTHON="$ENGINE/.venv/bin/python"
if [[ -x ".venv/bin/python" ]]; then
  PYTHON="$PWD/.venv/bin/python"
fi
if [[ ! -x "$PYTHON" ]]; then
  print '未找到 Python 环境，请查看 README 的安装步骤。'
  exit 1
fi
exec "$PYTHON" -B -m altvoice --open
