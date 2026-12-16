"""Разовый вход через терминал API-контейнера. Пароли и коды не сохраняются."""
import asyncio
import getpass
import json
import os

from app.infrastructure.telegram.live_music import SESSION


async def login() -> None:
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    os.umask(0o077)
    SESSION.parent.mkdir(mode=0o700, exist_ok=True)
    if SESSION.exists():
        raise SystemExit("Сессия уже создана. Для смены аккаунта см. DEPLOY.md.")
    api_id = int(getpass.getpass("Telegram api_id: ").strip())
    api_hash = getpass.getpass("Telegram api_hash: ").strip()
    client = TelegramClient(StringSession(), api_id, api_hash, device_model="QazaqMusic Search")
    try:
        await client.start(
            phone=lambda: getpass.getpass("Номер Telegram с кодом страны: "),
            code_callback=lambda: getpass.getpass("Код Telegram: "),
            password=lambda: getpass.getpass("Пароль двухэтапной проверки: "),
        )
        if (await client.get_me()).bot:
            raise SystemExit("Нужен пользовательский аккаунт поиска.")
        data = {"api_id": api_id, "api_hash": api_hash, "session": client.session.save()}
        tmp = SESSION.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.chmod(0o600)
        tmp.replace(SESSION)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(login())
