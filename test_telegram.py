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
