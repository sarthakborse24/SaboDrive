import asyncio
import os

from engine import BLOCK, Drive
from local import Mock


def test_offline_and_seek(tmp_path):
    async def run():
        remote = Mock(tmp_path / "remote")
        d = Drive(tmp_path, remote, bytes(32), BLOCK + 28)
        folder = await d.add("root", "travel", True, True)
        p = tmp_path / "film"
        raw = os.urandom(6 * BLOCK + 75)
        p.write_bytes(raw)
        i = await d.import_file(folder, p)
        await d.process(i)
        original = remote.read
        calls = []

        async def trace(*args):
            calls.append(args)
            return await original(*args)

        remote.read = trace
        assert await d.stream(i, 0, BLOCK) == raw[:BLOCK]
        assert await d.stream(i, BLOCK, BLOCK) == raw[BLOCK : 2 * BLOCK]
        await asyncio.sleep(0.05)
        assert len(calls) == 3
        assert await d.stream(i, 6 * BLOCK, 200) == raw[-75:]
        assert d.sequence[i][1] == 0
        await d.stop_reads()
        await d.pin(folder)
        d.evict(0)
        d.db.close()
        d = Drive(tmp_path, remote, bytes(32))
        before = len(calls)
        await d.download(i, tmp_path / "offline-copy")
        assert (tmp_path / "offline-copy").read_bytes() == raw
        assert len(calls) == before
        await d.pin(folder, True)
        await asyncio.gather(d.read(i, 0, 16), d.read(i, 0, 15))
        assert len(calls) == before + 1
        d.db.close()

    asyncio.run(run())
