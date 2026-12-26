#!/bin/sh
set -e
cd "$(dirname "$0")"
if [ ! -f .venv/installed.txt ]; then
  echo "第一次启动，正在准备，大约一分钟..."
  python3 -m venv .venv
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  echo ok > .venv/installed.txt
fi
exec .venv/bin/python bmguangya.py "$@"
