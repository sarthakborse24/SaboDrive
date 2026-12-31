import asyncio
from unittest.mock import AsyncMock
from unittest.mock import Mock as Spy

import pytest

from engine import Drive
from local import Mock


def test_phone_documents(tmp_path):
    async def run():
        mock = Mock(tmp_path / "remote")
        d = Drive(tmp_path / "profile", mock, bytes(32))
        folder = await d.add("root", "Vacation", True)
        private = await d.add("root", "Secret", True, True)
        await d.backup()
        ch = d.channel(folder)
        p = tmp_path / "file"
        data = b"phone" * 200000
        p.write_bytes(data)
        message = await mock.put(ch, p, "file")
        mock.incoming = AsyncMock(
            return_value=(message, [(message, "../unsafe", len(data), 1000)])
        )
        mock.peer = AsyncMock()
        mock.invalidate = Spy()
        mock.read = AsyncMock(wraps=mock.read)
        for disallowed in ("index", "unknown", private):
            with pytest.raises(PermissionError):
                await d.scan(disallowed)
        mock.incoming.assert_not_called()
        assert await d.scan(folder) == 1
        assert await d.scan(folder) == 0
        mock.read.assert_not_called()
        entry = d.one("select rowid,name from inbox")
        assert entry["name"] == f"Telegram-{message}.bin"
        i = await d.import_message(entry[0])
        assert await d.read(i, 524280, 22) == data[524280:524302]
        with pytest.raises(FileNotFoundError):
            await d.import_message(entry[0])
        r = Drive(tmp_path / "restore", mock, bytes(32))
        r.restore((d.home / "snapshot.enc").read_bytes())
        assert await r.scan(folder) == 0
        await r.verify_remote(i)
        r.db.close()
        d.db.close()

    asyncio.run(run())
