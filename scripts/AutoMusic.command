#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
umask 077
py=".music/venv/bin/python"
if [ ! -x "$py" ] || [ ! -f .music/telegram.json ]; then
  echo 'Сначала войдите в Telegram через TelegramLogin.command.'
  exit 1
fi
if ! "$py" -c 'import mutagen' 2>/dev/null; then
  "$py" -m pip install --disable-pip-version-check 'mutagen==1.47.0'
fi
exec "$py" -m scripts.auto_music
