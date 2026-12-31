import asyncio
import subprocess
from pathlib import Path

import pytest

from engine import Drive
from local import Mock
from mount import Mount

HOST = Path("build/host/Drive.exe")


@pytest.mark.skipif(
    not HOST.exists(), reason="Publish .NET host before running callback integration"
)
def test_host_bridge(tmp_path):
    async def run():
        drive = Drive(tmp_path, Mock(tmp_path / "remote"), bytes(32), 8192)
        mount = Mount(drive)
        mount.proc = subprocess.Popen(
            [str(HOST), "--probe"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            await asyncio.wait_for(mount.serve(), 20)
            assert mount.proc.wait(timeout=5) == 0, mount.proc.stderr.read()
            assert not mount.handles
            item = drive.one("select id from transfer_queue")[0]
            await drive.process(item)
            assert await drive.read(item, 234, 16384) == bytes(
                x % 251 for x in range(234, 234 + 16384)
            )
        finally:
            if mount.proc.poll() is None:
                mount.proc.kill()
            mount.proc.wait()
            drive.db.close()

    asyncio.run(run())
