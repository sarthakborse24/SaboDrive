import asyncio
import base64

import pytest

from engine import Drive
from local import Mock
from mount import Mount


@pytest.mark.parametrize("crash", [True, False])
def test_partial_not_uploaded(tmp_path, crash):
    async def run():
        mock = Mock(tmp_path / "mock")
        d = Drive(tmp_path, mock, bytes(32))
        m = Mount(d)
        i = (await m.dispatch("create", path=r"\partial.bin"))["id"]
        await m.dispatch("write", i, data=base64.b64encode(b"partial"))
        if crash:
            d.db.close()
            d = Drive(tmp_path, mock, bytes(32))
        else:
            with pytest.raises(ValueError):
                await m.dispatch("write", i, data="!")
            await m.dispatch("close", i)
        assert d.node(i)["state"] == "interrupted"
        assert not d.one("select * from transfer_queue")
        assert (await d.recover_copy(i, tmp_path)).read_bytes() == b"partial"
        with pytest.raises(FileExistsError):
            await d.recover_copy(i, tmp_path)
        d.db.close()

    asyncio.run(run())


def test_dirty_snapshot(tmp_path):
    async def run():
        mock = Mock(tmp_path / "mock")
        d = Drive(tmp_path, mock, bytes(32))
        i = await d.add("root", "A", True)
        original = mock.put

        async def delayed(*args):
            d.recycle(i)
            return await original(*args)

        mock.put = delayed
        await d.backup()
        d.db.close()
        d = Drive(tmp_path, mock, bytes(32))
        assert d.one("select 1 from revisions where current!=saved")
        mock.put = original
        await d.backup()
        assert d.one("select 1 from revisions where current=saved")
        d.db.close()

    asyncio.run(run())


def test_missing_duplicate_and_rename_failure(tmp_path):
    async def run():
        mock = Mock(tmp_path / "mock")
        d = Drive(tmp_path, mock, bytes(32))
        f = await d.add("root", "folder", True)

        async def fail(*args):
            raise ConnectionError()

        mock.rename = fail
        with pytest.raises(ConnectionError):
            await d.move(f, "root", "changed")
        assert d.node(f)["name"] == d.channel(f)["title"] == "folder"
        src = tmp_path / "a"
        src.write_bytes(b"important")
        i = await d.import_file(f, src)
        await d.process(i)
        await d.read(i, 0, 9)
        msg = d.one("select msg from file_parts where content=?", i)[0]
        (mock.path / str(d.channel(f)["peer"]) / str(msg)).unlink()
        with pytest.raises(FileNotFoundError):
            await d.verify_remote(i)
        src.rename(tmp_path / "b")
        j = await d.import_file(f, tmp_path / "b")
        await d.process(j)
        assert d.node(j)["content"] == j
        await d.verify_remote(j)
        d.db.close()

    asyncio.run(run())
