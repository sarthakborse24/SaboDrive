import asyncio
import base64
import os

import pytest

from engine import Drive
from local import Mock
from mount import Mount


@pytest.mark.parametrize("replace", [False, True])
def test_versions(tmp_path, replace):
    async def run():
        key = os.urandom(32)
        remote = Mock(tmp_path / "storage")
        d = Drive(tmp_path / "a", remote, key, 100)
        folder = await d.add("root", "Folder", True, True)
        p = tmp_path / "notes.txt"
        original = b"abcdef" * 60
        p.write_bytes(original)
        i = await d.import_file(folder, p)
        await d.process(i)
        await d.pin(i)
        m = Mount(d)
        await m.dispatch("open", path=r"\Folder\notes.txt")
        if replace:
            await m.dispatch("overwrite", i)
        await m.dispatch(
            "write", i, offset=0 if replace else 2, data=base64.b64encode(b"NEW")
        )
        expected = b"NEW" if replace else b"abNEW" + original[5:]
        await m.dispatch("close", i)
        await d.backup()
        prior = Drive(tmp_path / "before", remote, key)
        prior.restore((d.home / "snapshot.enc").read_bytes())
        assert await prior.read(i, 0, 999) == original
        prior.db.close()
        d.db.close()
        d = Drive(tmp_path / "a", remote, key)
        await d.process(i)
        assert await d.read(i, 0, 999) == expected
        old = d.one("select id from nodes where deleted is not null")[0]
        after = Drive(tmp_path / "after", remote, key)
        after.restore((d.home / "snapshot.enc").read_bytes())
        after.recycle(old, True)
        assert await after.read(old, 0, 999) == original
        assert await after.read(i, 0, 999) == expected
        after.db.close()
        d.db.close()

    asyncio.run(run())


def test_interrupted_edit(tmp_path):
    async def run():
        mock = Mock(tmp_path / "mock")
        d = Drive(tmp_path, mock, bytes(32))
        p = tmp_path / "draft"
        p.write_bytes(b"original")
        i = await d.import_file("root", p)
        await d.process(i)
        await d.edit(i, True)
        d.stage(i).write_bytes(b"partial")
        d.db.close()
        d = Drive(tmp_path, mock, bytes(32))
        old = d.restore_previous(i)
        assert await d.read(old, 0, 8) == b"original"
        assert d.stage(i).read_bytes() == b"partial"
        assert d.children("root")[0]["id"] == old
        d.db.close()

    asyncio.run(run())
