#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
umask 077
if [ ! -x .music/venv/bin/python ]; then
  python3 -m venv .music/venv
fi
.music/venv/bin/python -m pip install --disable-pip-version-check 'Telethon==1.46.0' 'mutagen==1.47.0' 'imageio-ffmpeg==0.6.0'
echo 'Ключи приложения доступны в https://my.telegram.org/apps'
echo 'Сессия получит доступ к аккаунту Telegram. Для импорта можно использовать отдельный аккаунт.'
exec .music/venv/bin/python -m scripts.music login
