"""Manual only. Use a separate Windows user and disposable Telegram account."""

import asyncio
import os
from pathlib import Path

import pytest

from local import uid
from telegram_store import Telegram


@pytest.mark.skipif(
    os.environ.get("SABO_TELEGRAM_TEST") != "create-private-test-channel",
    reason="Dedicated Telegram account opt-in required",
)
def test_live_transport(tmp_path):
    async def run():
        account = os.environ["SABO_TEST_USER_ID"]
        assert account.isdecimal()
        tg = Telegram(Path(os.environ["LOCALAPPDATA"]) / "SaboDrive" / "account.enc")
        try:
            assert await tg.connect()
            me = await tg.client.get_me()
            if str(me.id) != account:
                raise PermissionError("Expected a dedicated test account")
            marker = "SaboDrive/v1/" + uid()
            peer, token = await tg.create("SaboDrive Test " + uid()[:8], marker)
            channel = {"peer": peer, "token": token, "marker": marker}
            data = os.urandom(1048599)
            file = tmp_path / "probe.bin"
            file.write_bytes(data)
            msg = await tg.put(channel, file, file.name)
            assert await tg.read(channel, msg, 524280, 128) == data[524280:524408]
            assert await tg.read(channel, msg, 0, len(data)) == data
        finally:
            await tg.client.disconnect()

    asyncio.run(run())
