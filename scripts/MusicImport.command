#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
umask 077
if [ ! -x .music/venv/bin/python ]; then
  echo 'Для первого входа откройте TelegramLogin.command'
  exit 1
fi
exec .music/venv/bin/python -m scripts.chart_import menu
