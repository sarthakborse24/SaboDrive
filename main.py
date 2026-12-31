import asyncio
import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import QLockFile, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QStyle,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qasync import QEventLoop
from telethon.errors import FloodWaitError

from engine import Drive
from keys import MAGIC, export_key, load_key
from local import Mock, configure, load_secret, save_secret
from mount import Mount
from telegram_store import Telegram


def button(layout, text, fn):
    b = QPushButton(text)
    b.clicked.connect(lambda: fn())
    layout.addWidget(b)
    return b


def field(layout, hint, hidden=False):
    f = QLineEdit()
    f.setPlaceholderText(hint)
    if hidden:
        f.setEchoMode(QLineEdit.Password)
    layout.addWidget(f)
    return f


class Window(QMainWindow):
    def __init__(self, home):
        super().__init__()
        self.home = home
        self.log = configure(home)
        self.setWindowTitle("SaboDrive")
        self.resize(1200, 780)
        self.setWindowIcon(self.style().standardIcon(QStyle.SP_DriveNetIcon))
        self.setStyleSheet("""
        QWidget { background:#0D1117; color:#e6edf3; font: 10pt 'Segoe UI'; }
        QPushButton,QLineEdit,QComboBox {background:#1b293f; padding:9px; border-radius:6px;}
        QPushButton:hover { background:#24558a; }
        QPushButton:disabled { color:#8995a5; }
        QTableWidget,QHeaderView::section { background:#111827; border:none; padding:8px; selection-background-color:#164e79; }
        QLabel#heading { font:600 22pt 'Segoe UI'; }
        QLabel#notice {color:#73d9cb;padding:8px;}
        """)
        self.notice = QLabel("Choose a storage profile")
        self.notice.setObjectName("notice")
        self.notice.setWordWrap(True)
        self.tasks = set()
        self.remote = None
        self.drive = None
        self.tray = None
        self.exiting = False
        self.setup()

    def launch(self, coro):
        async def guarded():
            try:
                await coro
            except Exception as e:
                self.log.error("Operation failed: %s", type(e).__name__)
                self.notice.setText(
                    "Operation failed • "
                    + type(e).__name__
                    + (
                        " • " + str(e.seconds) + "s wait"
                        if isinstance(e, FloodWaitError)
                        else ""
                    )
                )

        task = asyncio.get_event_loop().create_task(guarded())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def setup(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(160, 35, 160, 35)
        layout.addStretch()
        title = QLabel("SaboDrive")
        title.setObjectName("heading")
        layout.addWidget(title)
        note = QLabel(
            "Connect your personal Telegram account to create private storage channels. Telegram cloud files are not end-to-end encrypted. Use encrypted folders for sensitive files. Channel and upload limits apply. Keep independent copies.\n\nCreate an app in API Development Tools. Your session stays on this Windows profile. A local demo uses disk only."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        button(
            layout,
            "Open my.telegram.org",
            lambda: QDesktopServices.openUrl(QUrl("https://my.telegram.org")),
        )
        self.api = field(layout, "API ID")
        self.secret = field(layout, "API hash", True)
        self.phone = field(layout, "Phone with country code")
        self.code = field(layout, "Telegram verification code", True)
        self.password = field(layout, "Two-step password if requested", True)
        row = QHBoxLayout()
        layout.addLayout(row)
        button(row, "Send code", lambda: self.authenticate(self.send))
        button(row, "Resend", lambda: self.authenticate(self.resend))
        button(row, "Sign in", lambda: self.authenticate(self.login))
        if (self.home / "account.enc").exists():
            button(row, "Use saved session", lambda: self.authenticate(self.saved))
        button(
            layout,
            "Open local demo",
            lambda: self.authenticate(lambda: self.start(None)),
        )
        layout.addWidget(self.notice)
        layout.addStretch()
        self.setCentralWidget(panel)

    def authenticate(self, operation):
        if getattr(self, "signing_in", False):
            return
        self.signing_in = True

        async def run():
            try:
                await operation()
            finally:
                self.signing_in = False

        self.launch(run())

    async def resend(self):
        if not self.remote or not self.remote.code or not self.remote.code.next_type:
            self.notice.setText("Telegram has not offered a resend method.")
            return
        import math
        import time

        seconds = math.ceil(self.remote.next_code - time.monotonic())
        if seconds > 0:
            self.notice.setText(f"Resend available in {seconds} seconds.")
            return
        await self.remote.resend()
        self.notice.setText("New code requested. Enter the latest code.")

    async def send(self):
        if (
            self.remote
            and self.remote.code
            and self.phone.text().strip() == self.remote.phone
        ):
            await self.resend()
            return
        if self.remote:
            await self.remote.client.disconnect()
        self.remote = Telegram(
            self.home / "account.enc",
            {"id": int(self.api.text()), "hash": self.secret.text().strip()},
        )
        await self.remote.connect()
        await self.remote.request(self.phone.text().strip())
        self.notice.setText("Enter your code and select Sign in.")

    async def login(self):
        if not self.remote or not self.remote.code:
            self.notice.setText("Request a verification code first.")
            return
        code, pw = self.code.text(), self.password.text()
        self.code.clear()
        self.password.clear()
        if not await self.remote.login(code, pw):
            self.notice.setText(
                "Enter your two-step password and select Sign in again."
            )
            return
        await self.start(self.remote)

    async def saved(self):
        if self.remote:
            await self.remote.client.disconnect()
        self.remote = Telegram(self.home / "account.enc")
        if not await self.remote.connect():
            raise PermissionError()
        await self.start(self.remote)

    async def start(self, tg):
        if self.drive:
            return
        if tg:
            me = await tg.client.get_me()
            limit = await tg.limit(me.premium)
            profile = str(me.id)
        else:
            profile = "demo"
            limit = 8 * 1024**2
            if self.remote:
                await self.remote.client.disconnect()
        root = self.home / profile
        root.mkdir(exist_ok=True)
        keyfile = root / "key.enc"
        if not keyfile.exists():
            if (root / "index.sqlite").exists():
                raise PermissionError("Missing key")
            save_secret(keyfile, os.urandom(32).hex())
        self.key = load_secret(keyfile)
        self.remote = tg
        self.drive = Drive(
            root, tg or Mock(root / "mock"), bytes.fromhex(self.key), limit
        )
        self.key = self.drive.key.hex()
        if tg:
            self.drive.run(
                "insert or replace into accounts values(?,?,?)",
                me.id,
                me.first_name,
                int(bool(me.premium)),
            )
        self.mount = Mount(self.drive)
        self.saved_key = not tg or bool(
            self.drive.one("select 1 from settings where k='exported'")
        )
        self.drive.cache = (
            int((self.drive.one("select v from settings where k='cache'") or [5])[0])
            * 1024**3
        )
        self.capacity = int(
            (self.drive.one("select v from settings where k='capacity'") or [1024])[0]
        )
        self.label = (
            self.drive.one("select v from settings where k='label'") or ["SaboDrive"]
        )[0]
        self.parent_id = "root"
        self.page = "Files"
        self.notice.setParent(None)
        self.notice.setText(
            "Save your recovery key outside this PC and Telegram. Keep an independent backup."
        )
        panel = QWidget()
        layout = QHBoxLayout(panel)
        side = QVBoxLayout()
        layout.addLayout(side)
        side.addWidget(
            QLabel("  SABODRIVE\n\n  " + ("Telegram" if tg else "LOCAL DEMO"))
        )
        pages = ["Files", "Transfers", "Channels", "Recovery", "Recycle bin"]
        if tg:
            pages.insert(3, "Inbox")
        for name in pages:
            button(side, name, lambda n=name: self.show_page(n))
        side.addStretch()
        self.letter = QComboBox()
        self.letter.addItems(
            [c for c in "TUVWXYZSRQPONMLKJIHGFED" if not os.path.exists(c + ":\\")]
        )
        side.addWidget(self.letter)
        button(side, "Mount", lambda: self.launch(self.connect_drive()))
        button(side, "Unmount", lambda: self.launch(self.mount.unmount()))
        button(side, "Drive settings", self.settings_dialog)
        button(side, "Clear cache", lambda: self.drive.evict(0))
        button(side, "Backup now", lambda: self.launch(self.backup()))
        button(side, "Export key", self.export)
        button(side, "Restore index", self.restore)
        if tg:
            button(side, "Revoke & exit", lambda: self.launch(self.exit_app(True)))
        button(side, "Exit", lambda: self.launch(self.exit_app()))
        main = QVBoxLayout()
        layout.addLayout(main, 1)
        self.title = QLabel()
        self.title.setObjectName("heading")
        main.addWidget(self.title)
        self.search = field(main, "Filter by name")
        self.search.textChanged.connect(self.refresh)
        self.actions = QHBoxLayout()
        main.addLayout(self.actions)
        self.table = QTableWidget()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.doubleClicked.connect(self.enter)
        main.addWidget(self.table)
        main.addWidget(self.notice)
        self.setCentralWidget(panel)
        self.setAcceptDrops(True)
        self.show_page("Files")
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        menu = QMenu(self)
        menu.addAction("Show SaboDrive", self.showNormal)
        menu.addAction("Exit", lambda: self.launch(self.exit_app()))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.showNormal())
        self.tray.show()
        if self.drive.one("select 1 from nodes where state='interrupted'"):
            self.notice.setText(
                "Interrupted writes found. Open Recovery to save partial copies."
            )
        self.updates = QTimer(self)
        self.updates.timeout.connect(self.update_progress)
        self.updates.start(750)
        self.worker = asyncio.create_task(self.work())

    def update_progress(self):
        if self.page != "Transfers":
            return
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 0)
            i = cell.data(Qt.UserRole)
            if i in self.drive.progress:
                status = self.drive.one(
                    "select status,progress from transfer_queue where id=?", i
                )
                if status:
                    self.table.item(row, 1).setText(str(status["progress"]))
                    self.table.item(row, 3).setText(
                        self.drive.progress[i]
                        if status["status"] == "active"
                        else status["status"]
                    )

    def settings_dialog(self):
        label, ok = QInputDialog.getText(self, "Volume", "Drive label", text=self.label)
        if not ok or not label:
            return
        capacity, ok = QInputDialog.getInt(
            self,
            "Display only",
            "Virtual capacity in GiB. This is not Telegram quota.",
            self.capacity,
            1,
            1000000,
        )
        if not ok:
            return
        cache, ok = QInputDialog.getInt(
            self, "Cache", "Maximum cache GiB", self.drive.cache // 1024**3, 1, 1000
        )
        if not ok:
            return
        for k, v in [("capacity", capacity), ("cache", cache), ("label", label)]:
            self.drive.run("insert or replace into settings values(?,?)", k, v)
        self.label, self.capacity, self.drive.cache = label, capacity, cache * 1024**3
        self.drive.evict(self.drive.cache)
        self.notice.setText("Saved - remount to apply volume changes")

    def allowed(self):
        if not self.saved_key:
            self.notice.setText(
                "Use Export key first. Save the secret key on secure removable storage."
            )
        return self.saved_key

    async def connect_drive(self):
        if not self.allowed():
            return
        await self.mount.start(
            self.letter.currentText(), self.label, self.capacity * 1024**3
        )
        self.notice.setText("Mounted - capacity is a display value only")

    def export(self):
        path = QFileDialog.getSaveFileName(
            self,
            "Save secret recovery key on removable storage",
            "",
            "Recovery key (*.key)",
        )[0]
        if not path:
            return
        first, ok = QInputDialog.getText(
            self,
            "Protect recovery key",
            "New passphrase (12+ characters). Store it separately.",
            QLineEdit.Password,
        )
        if not ok:
            return
        second, ok = QInputDialog.getText(
            self, "Confirm passphrase", "Repeat recovery passphrase", QLineEdit.Password
        )
        if not ok:
            return
        if first != second or len(first) < 12:
            self.notice.setText(
                "Passphrases must match and contain at least 12 characters."
            )
            return
        self.launch(self.write_key(Path(path), first))

    async def write_key(self, path, passphrase):
        key = self.drive.key
        await asyncio.to_thread(export_key, path, key, passphrase)
        if self.drive.key != key:
            raise ValueError("Profile changed")
        self.saved_key = True
        self.drive.run("insert or replace into settings values('exported',1)")
        self.notice.setText(
            "Encrypted key saved. Losing the file or passphrase can prevent recovery."
        )

    def restore(self):
        key = QFileDialog.getOpenFileName(
            self, "Recovery key", "", "Recovery key (*.key)"
        )[0]
        if not key:
            return
        path = QFileDialog.getOpenFileName(
            self, "Encrypted snapshot", "", "Backup (*.enc)"
        )[0]
        if not path:
            return
        try:
            with open(key, "rb") as f:
                protected = f.read(len(MAGIC)) == MAGIC
        except OSError:
            self.notice.setText("Cannot read selected key.")
            return
        password = ""
        if protected:
            password, ok = QInputDialog.getText(
                self, "Unlock key", "Recovery passphrase", QLineEdit.Password
            )
            if not ok:
                return
        self.launch(self.load_backup(Path(key), Path(path), password))

    async def load_backup(self, key, path, password):
        if self.mount.proc or path.stat().st_size > 256 * 1024**2:
            raise ValueError()
        secret = await asyncio.to_thread(load_key, key, password)
        blob = await asyncio.to_thread(path.read_bytes)
        self.drive.restore(blob, secret)
        self.key = secret.hex()
        self.saved_key = True
        self.drive.run("insert or replace into settings values('exported',1)")
        self.refresh()
        self.notice.setText(
            "Index restored. Verify remote files before relying on this profile."
        )

    async def backup(self):
        if not self.allowed():
            return
        await self.drive.backup()
        self.notice.setText("Verified • " + str(self.drive.home / "snapshot.enc"))

    def show_page(self, name):
        self.page = name
        while self.actions.count():
            self.actions.takeAt(0).widget().deleteLater()
        for label in {
            "Files": [
                "Up",
                "New folder",
                "Encrypted folder",
                "Upload",
                "Download",
                "Verify",
                "Rename",
                "Recycle",
            ],
            "Transfers": [
                "Pause",
                "Resume",
                "Cancel",
                "Prioritize",
                "Pause all",
                "Resume all",
                "Clear completed",
            ],
            "Channels": ["Scan for documents"] if self.remote else [],
            "Inbox": ["Import document"],
            "Recovery": ["Save partial copy", "Restore previous version"],
            "Recycle bin": ["Restore"],
        }[name]:
            if label == "Encrypted folder" and self.parent_id != "root":
                continue
            button(self.actions, label, lambda s=label: self.action(s))
        if name == "Files":
            menu = QMenu(self)
            for action in [
                "Keep offline",
                "Release offline copy",
                "Copy to folder",
                "Move to folder",
                "Import folder",
            ]:
                menu.addAction(action, lambda checked=False, a=action: self.action(a))
            more = QPushButton("More")
            more.setMenu(menu)
            self.actions.addWidget(more)
        button(self.actions, "Refresh", self.refresh)
        self.refresh()

    def selected(self):
        r = self.table.currentRow()
        return (
            self.table.item(r, 0).data(Qt.UserRole)
            if r >= 0 and self.table.item(r, 0)
            else None
        )

    def refresh(self):
        d = self.drive
        self.title.setText(
            self.page
            + (
                "   /   " + (d.node(self.parent_id)["name"] or "SaboDrive")
                if self.page == "Files"
                else ""
            )
        )
        headers = ["Name", "Type", "Bytes", "State"]
        if self.page == "Transfers":
            headers = ["Name", "Verified bytes", "Total", "Status", "Error"]
            rows = d.db.execute(
                "select id,name,progress,size,status,error from transfer_queue join nodes using(id) order by priority desc"
            )
        elif self.page == "Inbox":
            headers = ["Name", "Channel", "Bytes", "Message"]
            rows = d.db.execute(
                "select inbox.rowid,name,title,size,msg from inbox join channels on inbox.channel=channels.id where imported is null"
            )
        elif self.page == "Recovery":
            headers = ["Name", "Source", "Saved bytes", "Expected bytes"]
            rows = d.db.execute(
                "select id,name,coalesce(kind,'Unknown'),size,expected from nodes left join journal using(id) where state='interrupted'"
            )
        elif self.page == "Channels":
            headers = ["Title", "Channel ID"]
            rows = d.db.execute("select id,title,peer from channels")
        else:
            items = (
                d.children(self.parent_id)
                if self.page == "Files"
                else d.db.execute("select * from nodes where deleted is not null")
            )
            pinned = {file.name for file in (d.home / "offline").iterdir()}
            rows = [
                (
                    x["id"],
                    x["name"],
                    ("Folder" if x["dir"] else "File")
                    + (" • AES" if x["encrypted"] else ""),
                    x["size"],
                    "Offline" if x["id"] in pinned else x["state"],
                )
                for x in items
            ]
        selected = self.selected()
        self.table.setRowCount(0)
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for x in rows:
            if self.search.text().casefold() not in x[1].casefold():
                continue
            r = self.table.rowCount()
            self.table.insertRow(r)
            for c, val in enumerate(x[1:]):
                cell = QTableWidgetItem(str(val if val is not None else ""))
                cell.setData(Qt.UserRole, x[0])
                self.table.setItem(r, c, cell)
            if selected == x[0]:
                self.table.selectRow(r)

    def enter(self):
        if (
            self.page == "Files"
            and self.selected()
            and self.drive.node(self.selected())["dir"]
        ):
            self.parent_id = self.selected()
            self.show_page("Files")

    def action(self, s):
        i = self.selected()
        if self.page == "Transfers":
            if i or s in ("Pause all", "Resume all", "Clear completed"):
                self.drive.control(s, None if s.endswith(" all") else i)
                self.notice.setText(
                    "Pause and cancel stop at part boundaries. Staging is retained. Resume restarts a cancelled transfer."
                )
                self.refresh()
            return
        if i and s == "Scan for documents":
            self.launch(self.scan(i))
        elif i and s == "Import document":
            self.launch(self.import_message(i))
        elif s == "Up":
            self.parent_id = self.drive.node(self.parent_id)["parent"] or "root"
            self.show_page("Files")
        elif s == "Upload":
            self.launch(
                self.imports(QFileDialog.getOpenFileNames(self)[0], self.parent_id)
            )
        elif s.endswith("folder") or (s == "Rename" and i):
            name, ok = QInputDialog.getText(self, s, "Name")
            if ok:
                self.launch(self.change(s, i, name))
        elif s == "Import folder":
            path = QFileDialog.getExistingDirectory(self, "Import folder")
            if path:
                self.launch(self.imports([path], self.parent_id))
        elif i and s in ("Copy to folder", "Move to folder"):
            self.choose_destination(i, s)
        elif i and s == "Restore previous version":
            self.launch(self.restore_previous(i))
        elif i and s == "Save partial copy":
            folder = QFileDialog.getExistingDirectory(self)
            if folder:
                self.launch(self.recover(i, Path(folder)))
        elif i and s in ("Keep offline", "Release offline copy"):
            self.launch(self.offline(i, s == "Release offline copy"))
        elif i and s == "Verify":
            self.launch(self.check_file(i))
        elif i and s == "Download":
            item = self.drive.node(i)
            if item["dir"] or item["state"] != "ready":
                return
            folder = QFileDialog.getExistingDirectory(self)
            if folder:
                self.launch(self.drive.download(i, Path(folder) / item["name"]))
        elif i:
            self.launch(self.change(s, i, ""))

    async def scan(self, i):
        if not self.allowed():
            return
        count = await self.drive.scan(i)
        self.show_page("Inbox")
        self.notice.setText(
            f"{count} new documents in this batch. Scan again for the next 100 messages."
        )

    async def import_message(self, i):
        if not self.allowed():
            return
        self.notice.setText("Reading document to calculate checksums…")
        await self.drive.import_message(i)
        self.refresh()
        self.notice.setText("Document linked and index verified.")

    def choose_destination(self, i, s):
        if self.drive.node(i)["dir"]:
            self.notice.setText("Choose a synchronized file.")
            return
        paths = {}
        stack = [("SaboDrive", "root")]
        while stack:
            path, folder = stack.pop()
            paths[path] = folder
            for row in self.drive.db.execute(
                "select id,name from nodes where parent=? and dir=1 and deleted is null",
                (folder,),
            ):
                stack.append((path + "/" + row["name"], row["id"]))
        choice, ok = QInputDialog.getItem(
            self, s, "Destination folder", sorted(paths), 0, False
        )
        if ok:
            self.launch(self.copy_to(i, paths[choice], s == "Move to folder"))

    async def copy_to(self, i, parent, move):
        if not self.allowed():
            return
        await self.drive.copy_to(i, parent, move)
        self.refresh()
        self.notice.setText(
            "Check Transfers for queued copies. Moves preserve the source until verification."
        )

    async def offline(self, i, release):
        self.notice.setText("Updating offline copies…")
        await self.drive.pin(i, release)
        self.refresh()
        self.notice.setText("Offline copies updated")

    async def check_file(self, i):
        self.notice.setText("Checking remote contents without cache…")
        await self.drive.verify_remote(i)
        self.notice.setText("Remote parts verified")

    async def restore_previous(self, i):
        self.drive.restore_previous(i)
        self.refresh()
        self.notice.setText(
            "Previous version restored. Partial bytes retained in Recovery."
        )
        await self.backup()

    async def recover(self, i, folder):
        dest = await self.drive.recover_copy(i, folder)
        self.notice.setText(f"Saved {dest.name}. Verify contents before reimporting.")

    async def change(self, s, i, name):
        if not self.allowed():
            return
        d = self.drive
        if s.endswith("folder"):
            await d.add(self.parent_id, name, True, s.startswith("Encrypted"))
        elif s == "Rename":
            await d.move(i, self.parent_id, name)
        elif s in ("Recycle", "Restore"):
            d.recycle(i, s == "Restore")
        elif s == "Prioritize":
            d.run("update transfer_queue set priority=priority+1 where id=?", i)
        else:
            d.run(
                "update transfer_queue set status=? where id=? and status!='complete'",
                "paused" if s == "Pause" else "queued",
                i,
            )
        self.refresh()
        if self.page != "Transfers":
            await self.backup()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and self.page == "Files":
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.launch(
            self.imports([u.toLocalFile() for u in e.mimeData().urls()], self.parent_id)
        )
        e.setDropAction(Qt.CopyAction)
        e.accept()

    async def imports(self, paths, parent):
        if not self.allowed():
            return
        skipped = 0
        for path in paths:
            if not path:
                continue
            entry = Path(path)
            if not entry.is_absolute() or entry.resolve().is_relative_to(
                self.home.resolve()
            ):
                raise PermissionError("Cannot import application data")
            skipped += await self.drive.import_tree(parent, entry)
            self.refresh()
        if skipped:
            self.notice.setText(f"Skipped {skipped} links or temporary files.")

    async def work(self):
        next_attempt = 0
        while not self.exiting:
            row = self.drive.one(
                "select id from transfer_queue where status='queued' order by priority desc,rowid limit 1"
            )
            if row:
                try:
                    await self.drive.process(row[0])
                except FloodWaitError as e:
                    self.notice.setText(f"Telegram requested a {e.seconds}s pause")
                    await asyncio.sleep(e.seconds)
                    self.drive.run(
                        "update transfer_queue set status='queued' where id=? and status='failed'",
                        row[0],
                    )
                except Exception as e:
                    self.notice.setText(
                        "Transfer failed • " + type(e).__name__ + " • Resume to retry"
                    )
                self.refresh()
            else:
                now = asyncio.get_running_loop().time()
                if (
                    self.saved_key
                    and now >= next_attempt
                    and not self.drive.backup_lock.locked()
                    and self.drive.one("select 1 from revisions where current!=saved")
                ):
                    next_attempt = now + 30
                    try:
                        await self.backup()
                    except FloodWaitError as e:
                        next_attempt = asyncio.get_running_loop().time() + e.seconds
                        self.notice.setText(f"Index backup paused for {e.seconds}s")
                    except Exception:
                        self.notice.setText(
                            "Index backup failed. Use Backup now to retry."
                        )
                    self.refresh()
                await asyncio.sleep(0.5)

    def closeEvent(self, event):
        if self.tray and self.tray.isSystemTrayAvailable():
            self.hide()
            event.ignore()
        else:
            event.ignore()
            self.launch(self.exit_app())

    async def exit_app(self, revoke=False):
        self.exiting = True
        if self.drive:
            self.updates.stop()
            await self.mount.unmount()
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            await self.drive.stop_reads()
        if self.remote:
            if revoke:
                await self.remote.client.log_out()
                (self.home / "account.enc").unlink(missing_ok=True)
            await self.remote.client.disconnect()
        pending = self.tasks - {asyncio.current_task()}
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if self.drive:
            self.drive.db.close()
        QApplication.quit()


if __name__ == "__main__":
    network_log = logging.getLogger("telethon")
    network_log.addHandler(logging.NullHandler())
    network_log.propagate = False
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    home = Path(os.environ["LOCALAPPDATA"]) / "SaboDrive"
    home.mkdir(exist_ok=True)
    lock = QLockFile(str(home / "instance.lock"))
    if not lock.tryLock(0):
        sys.exit(1)
    window = Window(home)
    window.show()
    with loop:
        loop.run_forever()
