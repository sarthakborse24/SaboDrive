import asyncio
import time

import pytest

from engine import Drive
from local import Mock, uid


def test_10000_entries(tmp_path):
    d = Drive(tmp_path, Mock(tmp_path / "storage"), bytes(32))
    with d.db:
        d.db.executemany(
            "insert into nodes values(?,'root',?,0,null,0,0,null,0,'ready',0,null,?)",
            [(uid(), str(i), uid()) for i in range(10000)],
        )
    t = time.perf_counter()
    assert len(d.children("root")) == 10000
    print(f"10k listing {(time.perf_counter() - t) * 1000:.1f} ms")
    d.db.close()


@pytest.mark.parametrize("size", [0, 8192])
def test_index_failure(tmp_path, size):
    async def run():
        remote = Mock(tmp_path / "storage")
        d = Drive(tmp_path, remote, bytes(32))
        p = tmp_path / "file.bin"
        p.write_bytes(bytes(size))
        i = await d.import_file("root", p)
        read = remote.read

        async def bad(ch, *args):
            if ch["id"] == "index":
                return b"bad"
            return await read(ch, *args)

        remote.read = bad
        with pytest.raises(IOError):
            await d.process(i)
        assert d.stage(i).exists() and d.node(i)["state"] != "ready"
        remote.read = read
        await d.process(i)
        await d.download(i, tmp_path / "result")
        assert (tmp_path / "result").read_bytes() == bytes(size)
        d.db.close()

    asyncio.run(run())
