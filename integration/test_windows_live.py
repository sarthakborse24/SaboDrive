"""Opt-in real driver test, always backed by a temporary mock storage provider."""

import asyncio
import os
from pathlib import Path

import pytest

from engine import Drive
from local import Mock
from mount import Mount


@pytest.mark.skipif(
    os.environ.get("SABO_MOUNT_TEST") != "temporary", reason="WinFsp opt-in required"
)
def test_windows_volume(tmp_path):
    async def run():
        d = Drive(tmp_path, Mock(tmp_path / "remote"), os.urandom(32), 65536)
        m = Mount(d)
        letter = next(c for c in "ZYXWVUT" if not os.path.exists(c + ":\\"))
        root = Path(letter + ":\\")
        sample = os.urandom(300000)
        name = "Probe-" + os.urandom(8).hex()
        file = root / name / "данные.bin"

        def write():
            file.parent.mkdir()
            with file.open("xb") as stream:
                stream.write(sample)
                stream.flush()
                os.fsync(stream.fileno())

        try:
            await m.start(letter, "SaboDrive Probe")
            await asyncio.wait_for(asyncio.to_thread(write), 40)
            for _ in range(100):
                row = d.one("select id from transfer_queue")
                if row:
                    break
                await asyncio.sleep(0.1)
            assert row
            await d.process(row[0])
            assert await asyncio.to_thread(file.read_bytes) == sample
        finally:
            await m.unmount()
            await d.stop_reads()
            d.db.close()

    asyncio.run(run())
