import asyncio
import os

import pytest
from cryptography.exceptions import InvalidTag

from engine import BLOCK, Drive, split
from local import Mock, validate


@pytest.mark.parametrize(
    "name", ["..", "CON.txt", "a/b", "x\\y", "a:", "*", "NUL", "foo."]
)
def test_names(name):
    with pytest.raises(ValueError):
        validate(name)


def test_big():
    assert list(split(5000000000, 1900000000)) == [
        (0, 1900000000),
        (1900000000, 1900000000),
        (3800000000, 1200000000),
    ]


@pytest.mark.parametrize("encrypted", [True, False])
def test_roundtrip(tmp_path, encrypted):
    async def run():
        key = os.urandom(32)
        remote = Mock(tmp_path / "mock")
        d = Drive(tmp_path / "a", remote, key, BLOCK * 2 + 56, BLOCK)
        folder = await d.add("root", "Vacation", True, encrypted)
        sub = await d.add(folder, "गोवा", True)
        assert d.node(sub)["channel"] == folder
        data = os.urandom(BLOCK * 5 + 123)
        f = tmp_path / "a.jpg"
        f.write_bytes(data)
        i = await d.import_file(sub, f)
        original = remote.put
        calls = []

        async def fail(ch, path, name):
            calls.append(name)
            if len(calls) == 2:
                raise ConnectionError()
            return await original(ch, path, name)

        remote.put = fail
        with pytest.raises(ConnectionError):
            await d.process(i)
        assert d.stage(i).exists()
        d.db.close()
        d = Drive(tmp_path / "a", remote, key, cache=BLOCK)
        await d.process(i)
        assert len(calls) == 5 and not d.stage(i).exists()
        for pos in (0, BLOCK - 3, 2 * BLOCK - 5, len(data) - 10):
            assert await d.read(i, pos, 123456) == data[pos : pos + 123456]
        assert len(list((d.home / "cache").iterdir())) <= 1
        j = await d.import_file(folder, f)
        await d.process(j)
        assert d.node(j)["content"] == i
        d.recycle(i)
        await d.move(j, sub, "second.jpg")
        d.recycle(i, True)
        await d.backup()
        blob = (d.home / "snapshot.enc").read_bytes()
        r = Drive(tmp_path / "b", remote, key)
        with pytest.raises(InvalidTag):
            r.restore(blob[:-1] + bytes([blob[-1] ^ 1]))
        r.restore(blob)
        await r.download(j, tmp_path / "copy")
        assert (tmp_path / "copy").read_bytes() == data
        r.evict(0)
        part = (
            remote.path
            / str(r.channel(folder)["peer"])
            / str(r.one("select msg from file_parts where n=0")[0])
        )
        part.write_bytes(os.urandom(BLOCK))
        with pytest.raises((IOError, InvalidTag)):
            await r.read(i, 0, 10)
        part.unlink()
        with pytest.raises(FileNotFoundError):
            await r.read(j, 0, 10)
        d.db.close()
        r.db.close()

    asyncio.run(run())
