import asyncio
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from main import QApplication, QEventLoop, Window


def test_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    async def check():
        w = Window(tmp_path / "profile")
        w.show()
        await w.start(None)
        await w.change("New folder", None, "Vacation")
        w.table.selectRow(0)
        w.enter()
        src = tmp_path / "sample.bin"
        src.write_bytes(b"abc")
        await w.imports([src], w.parent_id)
        await asyncio.sleep(1)
        w.show_page("Transfers")
        assert w.table.item(0, 3).text() == "complete"
        w.worker.cancel()
        await asyncio.gather(w.worker, return_exceptions=True)
        w.tray.hide()
        w.hide()
        w.drive.db.close()

    with loop:
        loop.run_until_complete(check())
    asyncio.set_event_loop(None)
