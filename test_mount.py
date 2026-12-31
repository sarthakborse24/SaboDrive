import asyncio
import base64

from engine import Drive
from local import Mock
from mount import Mount


def test_callbacks(tmp_path):
    async def run():
        d = Drive(tmp_path, Mock(tmp_path / "mock"), bytes(32), 3)
        m = Mount(d)
        await m.dispatch("create", path=r"\Vacation", flag=True)
        i = (await m.dispatch("create", path=r"\vacation\测试.jpg"))["id"]
        await m.dispatch("open", path=r"\VACATION\测试.JPG")
        await m.dispatch("write", i, offset=3, data=base64.b64encode(b"xyz"))
        await m.dispatch("write", i, data=base64.b64encode(b"abc"))
        await m.dispatch("flush", i)
        await m.dispatch("close", i)
        assert d.node(i)["state"] == "writing"
        await m.dispatch("close", i)
        await d.process(i)
        assert await d.read(i, 1, 4) == b"bcxy"
        await m.dispatch("rename", i, r"\Vacation\photo.jpg")
        await m.dispatch("delete", i)
        assert d.node(i)["deleted"]
        d.db.close()

    asyncio.run(run())
