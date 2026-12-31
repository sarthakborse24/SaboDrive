import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from telegram_store import Telegram


def test_channel_guard(tmp_path):
    async def check():
        tg = Telegram(tmp_path / "unused", dict(id=123, hash="dummy"))
        tg.client = AsyncMock(
            return_value=NS(
                chats=[NS(id=1, username=None, creator=True)],
                full_chat=NS(about="different", participants_count=1),
            )
        )
        with pytest.raises(PermissionError):
            await tg.peer(dict(peer=1, token=2, marker="managed"))
        tg.client.return_value.full_chat.about = "managed"
        assert (await tg.peer(dict(peer=1, token=2, marker="managed"))).channel_id == 1

    asyncio.run(check())


def test_flood_wait_and_resend(tmp_path):
    import time

    from telethon import errors

    async def run():
        path = tmp_path / "account.enc"
        credentials = {"id": 42, "hash": "test"}
        tg = Telegram(path, credentials)
        tg.client = AsyncMock()
        tg.code = NS(next_type=None)
        with pytest.raises(PermissionError):
            await tg.resend()
        tg.code.next_type = True
        tg.next_code = time.monotonic() + 30
        with pytest.raises(TimeoutError):
            await tg.resend()
        tg.client.assert_not_called()
        tg.client.side_effect = errors.FloodWaitError(None, 60)
        with pytest.raises(errors.FloodWaitError):
            await tg.limit(False)
        new = Telegram(path, credentials)
        new.client = AsyncMock()
        with pytest.raises(errors.FloodWaitError):
            await new.create("demo", "marker")
        new.client.assert_not_called()

    asyncio.run(run())
