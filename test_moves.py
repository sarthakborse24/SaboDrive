import asyncio

import pytest

from engine import Drive
from local import Mock


def test_failure_keeps_source(tmp_path):
    async def run():
        remote = Mock(tmp_path / "mock")
        d = Drive(tmp_path / "profile", remote, bytes(32), 100)
        left = await d.add("root", "A", True)
        right = await d.add("root", "B", True, True)
        p = tmp_path / "sample"
        p.write_bytes(b"file")
        i = await d.import_file(left, p)
        await d.process(i)
        j = await d.copy_to(i, right, True)
        put = remote.put

        async def fail(*args):
            raise ConnectionError()

        remote.put = fail
        with pytest.raises(ConnectionError):
            await d.process(j)
        assert d.visible(i) and await d.read(i, 0, 4) == b"file"
        remote.put = put
        d.db.close()
        d = Drive(tmp_path / "profile", remote, bytes(32), 100)
        await d.process(j)
        assert not d.visible(i) and d.visible(j)
        assert await d.read(j, 0, 4) == b"file"
        assert d.node(j)["encrypted"]
        with pytest.raises(PermissionError):
            await d.copy_to(j, left)
        d.recycle(i, True)
        assert await d.read(i, 0, 4) == b"file"
        d.db.close()

    asyncio.run(run())


def test_directory(tmp_path):
    async def run():
        d = Drive(tmp_path / "profile", Mock(tmp_path / "mock"), bytes(32))
        folder = tmp_path / "import"
        sub = folder / "photos"
        sub.mkdir(parents=True)
        (sub / "desktop.ini").touch()
        (sub / "file.jpg").write_bytes(b"data")
        (sub / "empty").mkdir()
        assert await d.import_tree("root", folder) == 1
        assert d.one("select count(*) from transfer_queue")[0] == 1
        assert d.one("select count(*) from folders")[0] == 4
        assert d.one("select count(*) from channels")[0] == 1
        d.db.close()

    asyncio.run(run())


def test_cancel_during_last_part(tmp_path):
    async def run():
        remote = Mock(tmp_path / "mock")
        d = Drive(tmp_path / "profile", remote, bytes(32))
        p = tmp_path / "upload"
        p.write_bytes(b"cancel me")
        i = await d.import_file("root", p)
        d.control("Pause all")
        await d.process(i)
        assert d.stage(i).exists()
        d.control("Resume all")
        original = remote.put

        async def cancel(*args):
            d.control("Cancel", i)
            return await original(*args)

        remote.put = cancel
        await d.process(i)
        assert d.stage(i).exists()
        assert d.one("select status from transfer_queue")[0] == "cancelled"
        remote.put = original
        d.control("Resume all")
        assert d.one("select status from transfer_queue")[0] == "cancelled"
        d.control("Resume", i)
        await d.process(i)
        assert not d.stage(i).exists()
        assert await d.read(i, 0, 9) == b"cancel me"
        d.control("Clear completed")
        assert not d.one("select * from transfer_queue")
        d.db.close()

    asyncio.run(run())
