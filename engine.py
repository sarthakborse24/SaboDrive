import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from local import database, protect, uid, unprotect, validate
from snapshot import validate_index

BLOCK = 524288


class IntegrityError(IOError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def split(size, limit):
    if limit <= 0:
        raise ValueError("Invalid part size")
    for start in range(0, size, limit):
        yield start, min(limit, size - start)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def prepare(source, path, start, length, cipher, content, n):
    blocks = []
    check = hashlib.sha256()
    with source.open("rb") as src, path.open("wb") as out:
        src.seek(start)
        while length:
            data = src.read(min(length, BLOCK))
            if not data:
                raise IOError("Incomplete staging")
            length -= len(data)
            blocks.append(sha(data))
            check.update(data)
            if cipher:
                nonce = os.urandom(12)
                data = nonce + cipher.encrypt(
                    nonce, data, f"{content}:{n}:{len(blocks) - 1}".encode()
                )
            out.write(data)
    return check.hexdigest(), blocks


class Drive:
    def __init__(self, home, remote, key, limit=1900000000, cache=5 * 1024**3):
        self.home = Path(home)
        self.db = database(self.home)
        self.remote = remote
        restored = self.one("select v from settings where k='restored_key'")
        self.key = bytes.fromhex(unprotect(restored[0])) if restored else key
        self.cipher = AESGCM(self.key)
        self.limit = limit
        self.cache = cache
        self.lock = asyncio.Lock()
        self.move_lock = asyncio.Lock()
        self.backup_lock = asyncio.Lock()
        self.progress = {}
        self.reads = {}
        self.pin_lock = asyncio.Lock()
        self.edit_lock = asyncio.Lock()
        self.inbox_lock = asyncio.Lock()
        self.ahead = {}
        self.sequence = {}
        self.run(
            "update nodes set state='interrupted' where state in ('writing','importing')"
        )
        for row in self.db.execute(
            "select id from nodes where state='interrupted'"
        ).fetchall():
            self.interrupt(row[0])
        self.run("update transfer_queue set status='queued' where status='active'")

    def run(self, sql, *args):
        with self.db:
            return self.db.execute(sql, args)

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def node(self, i):
        row = self.one("select * from nodes where id=?", i)
        if not row:
            raise FileNotFoundError(i)
        return row

    def children(self, i):
        return self.db.execute(
            "select * from nodes where parent=? and deleted is null order by dir desc,fold(name)",
            (i,),
        ).fetchall()

    def channel(self, i):
        return self.one("select * from channels where id=?", i)

    async def ensure(self, i, title):
        async with self.lock:
            ch = self.channel(i)
            if ch:
                return ch
            marker = "SaboDrive/v1/" + uid()
            peer, token = await self.remote.create(title, marker)
            self.run(
                "insert into channels values(?,?,?,?,?)", i, title, peer, token, marker
            )
            return self.channel(i)

    async def add(self, parent, name, folder=False, encrypted=False):
        validate(name)
        p = self.node(parent)
        if not p["dir"] or p["deleted"]:
            raise NotADirectoryError()
        if self.one(
            "select id from nodes where parent=? and fold(name)=? and deleted is null",
            parent,
            name.casefold(),
        ):
            raise FileExistsError(name)
        i = uid()
        channel = p["channel"]
        if parent == "root":
            channel = i if folder else "root"
            await self.ensure(
                channel,
                name
                if folder and not encrypted
                else ("Private " + i[:10] if folder else "SaboDrive_Root"),
            )
        else:
            encrypted = p["encrypted"]
        now = time.time()
        self.run(
            "insert into nodes values(?,?,?,?,?,?,?,null,?,?,0,null,?)",
            i,
            parent,
            name,
            int(folder),
            channel,
            now,
            now,
            int(encrypted),
            "ready" if folder else "writing",
            i,
        )
        return i

    async def move(self, i, parent, name):
        async with self.move_lock:
            await self._move(i, parent, name)

    async def _move(self, i, parent, name):
        validate(name)
        item = self.node(i)
        p = self.node(parent)
        if i == "root" or not p["dir"] or p["deleted"]:
            raise ValueError()
        while p:
            if p["id"] == i:
                raise ValueError("Folder cycle")
            p = self.node(p["parent"]) if p["parent"] else None
        if item["parent"] != parent and self.node(parent)["channel"] != item["channel"]:
            raise ValueError("Cross-channel move requires verified copy")
        if self.one(
            "select 1 from nodes where parent=? and fold(name)=? and deleted is null and id!=?",
            parent,
            name.casefold(),
            i,
        ):
            raise FileExistsError(name)
        rename = parent == "root" and item["dir"] and not item["encrypted"]
        if rename:
            await self.remote.rename(self.channel(item["channel"]), name)
        try:
            with self.db:
                self.db.execute(
                    "update nodes set parent=?,name=? where id=?", (parent, name, i)
                )
                if rename:
                    self.db.execute(
                        "update channels set title=? where id=?",
                        (name, item["channel"]),
                    )
        except Exception:
            if rename:
                await self.remote.rename(self.channel(item["channel"]), item["name"])
            raise

    async def edit(self, i, truncate=False):
        async with self.edit_lock, self.pin_lock:
            row = self.node(i)
            if row["state"] != "ready" or row["dir"] or row["deleted"]:
                raise PermissionError()
            if self.stage(i).exists():
                raise FileExistsError("Existing staging copy")
            if truncate:
                self.stage(i).touch(exist_ok=False)
            else:
                if shutil.disk_usage(self.home).free < row["size"] + 1048576:
                    raise OSError("Insufficient staging space")
                await self.download(i, self.stage(i))
            previous, generation = uid(), uid()
            try:
                with self.db:
                    if tuple(self.node(i)) != tuple(row):
                        raise PermissionError("File changed during staging")
                    self.db.execute(
                        """insert into nodes select ?,parent,name,dir,channel,created,modified,?,encrypted,state,size,hash,content
                        from nodes where id=?""",
                        (previous, time.time(), i),
                    )
                    self.db.execute(
                        "insert into edits values(?,?,?)", (i, previous, generation)
                    )
                    self.db.execute(
                        "delete from transfer_queue where id=? and status='complete'",
                        (i,),
                    )
                    self.db.execute(
                        "insert into journal values(?,?,?,?)",
                        (i, "edit", row["size"], time.time()),
                    )
                    self.db.execute(
                        "update nodes set content=?,hash=null,state='writing',size=? where id=?",
                        (generation, self.stage(i).stat().st_size, i),
                    )
            except Exception:
                self.stage(i).unlink(missing_ok=True)
                raise
            pinned = self.home / "offline" / i
            if pinned.exists():
                pinned.rename(pinned.with_name(previous))

    def restore_previous(self, i):
        edit = self.one("select previous from edits where id=?", i)
        row = self.node(i)
        if not edit or row["state"] != "interrupted":
            raise ValueError("No interrupted replacement")
        # Preserve the interrupted UUID and its staging file for manual recovery.
        with self.db:
            self.db.execute("update nodes set deleted=? where id=?", (time.time(), i))
            self.db.execute(
                "update nodes set parent=?,name=?,deleted=null where id=?",
                (row["parent"], row["name"], edit[0]),
            )
            self.db.execute("delete from edits where id=?", (i,))
        return edit[0]

    def recycle(self, i, restore=False):
        if i == "root" or self.one("select 1 from edits where previous=?", i):
            raise PermissionError()
        if restore:
            row = self.node(i)
            if self.one(
                "select 1 from nodes where parent=? and fold(name)=? and deleted is null",
                row["parent"],
                row["name"].casefold(),
            ):
                suffix = Path(row["name"]).suffix
                name = (
                    f"Restored-{i[:12]}{suffix}"
                    if len(suffix) < 100
                    else f"Restored-{i[:12]}"
                )
                self.run("update nodes set name=?,deleted=null where id=?", name, i)
                return
        self.run(
            "update nodes set deleted=? where id=?", None if restore else time.time(), i
        )

    def stage(self, i):
        return self.home / "staging" / i

    def interrupt(self, i):
        path = self.stage(i)
        size = path.stat().st_size if path.is_file() else 0
        self.run(
            "update nodes set state='interrupted',size=? where id=? and state in ('writing','importing','interrupted')",
            size,
            i,
        )

    def begin_write(self, i, kind, expected=None):
        self.run("insert into journal values(?,?,?,?)", i, kind, expected, time.time())

    def queue(self, i):
        with self.stage(i).open("r+b") as stream:
            os.fsync(stream.fileno())
        info = self.stage(i).stat()
        with self.db:
            updated = self.db.execute(
                "update nodes set size=?,modified=?,state='staged' where id=? and state in ('writing','importing') and deleted is null",
                (info.st_size, info.st_mtime, i),
            )
            if not updated.rowcount:
                raise ValueError("Not a closed write")
            self.db.execute("delete from journal where id=?", (i,))
            self.db.execute(
                "insert into transfer_queue values(?,'queued',0,0,null,?)",
                (i, self.limit),
            )

    def inbox_parent(self, channel):
        if channel == "index" or not self.channel(channel):
            raise PermissionError()
        folder = self.node(channel)
        if not folder["dir"] or folder["encrypted"] or folder["deleted"]:
            raise PermissionError("Select an unencrypted managed folder")
        return folder

    async def scan(self, channel):
        async with self.inbox_lock:
            self.inbox_parent(channel)
            cursor = self.one("select last_msg from cursors where channel=?", channel)
            after = cursor[0] if cursor else 0
            last, rows = await self.remote.incoming(self.channel(channel), after)
            added = 0
            with self.db:
                for msg, name, size, stamp in rows:
                    if msg <= after or msg > last or size <= 0 or size > 4000000000:
                        continue
                    if self.one(
                        "select 1 from nodes join file_parts using(content) where channel=? and msg=?",
                        channel,
                        msg,
                    ):
                        continue
                    try:
                        validate(name)
                    except (ValueError, TypeError):
                        name = f"Telegram-{msg}.bin"
                    added += self.db.execute(
                        "insert or ignore into inbox values(?,?,?,?,?,null)",
                        (channel, msg, name, size, stamp),
                    ).rowcount
                self.db.execute(
                    "insert or replace into cursors values(?,?)", (channel, last)
                )
            return added

    async def import_message(self, rowid):
        async with self.inbox_lock:
            entry = self.one(
                "select * from inbox where rowid=? and imported is null", rowid
            )
            if not entry:
                raise FileNotFoundError()
            channel = entry["channel"]
            self.inbox_parent(channel)
            ch = self.channel(channel)
            await self.remote.peer(ch)
            self.remote.invalidate()
            hashes = []
            digest = hashlib.sha256()
            for pos, count in split(entry["size"], BLOCK):
                block = await self.remote.read(ch, entry["msg"], pos, count)
                if len(block) != count:
                    raise IOError("Telegram document incomplete")
                hashes.append(sha(block))
                digest.update(block)
            self.inbox_parent(channel)
            i = uid()
            name = entry["name"]
            if self.one(
                "select 1 from nodes where parent=? and fold(name)=? and deleted is null",
                channel,
                name.casefold(),
            ):
                suffix = Path(name).suffix
                name = "Telegram-" + i[:16] + (suffix if len(suffix) < 32 else "")
            with self.db:
                self.db.execute(
                    "insert into nodes values(?,?,?,0,?,?,?,null,0,'ready',?,?,?)",
                    (
                        i,
                        channel,
                        name,
                        channel,
                        entry["modified"],
                        entry["modified"],
                        entry["size"],
                        digest.hexdigest(),
                        i,
                    ),
                )
                self.db.execute(
                    "insert into file_parts values(?,0,0,?,?,?,?)",
                    (
                        i,
                        entry["size"],
                        entry["msg"],
                        digest.hexdigest(),
                        json.dumps(hashes),
                    ),
                )
                self.db.execute("update inbox set imported=? where rowid=?", (i, rowid))
                self.db.execute("update revisions set current=current+1")
            await self.backup()
            return i

    async def copy_to(self, i, parent, move=False):
        source = self.node(i)
        target = self.node(parent)
        if source["deleted"] or source["dir"] or source["state"] != "ready":
            raise ValueError("Select a synchronized file")
        if source["encrypted"] and not target["encrypted"]:
            raise PermissionError("Encrypted files require an encrypted destination")
        if move and target["channel"] == source["channel"]:
            await self.move(i, parent, source["name"])
            return i
        if (
            shutil.disk_usage(self.home).free
            < source["size"] + min(source["size"], self.limit) + 1048576
        ):
            raise OSError("Insufficient space for verified copy")
        new = await self.add(parent, source["name"])
        self.run("update nodes set state='importing' where id=?", new)
        self.begin_write(new, "move" if move else "copy", source["size"])
        try:
            await self.download(i, self.stage(new))
            if self.node(i)["content"] != source["content"]:
                raise IOError("Source changed")
            if move:
                self.run(
                    "insert into moves values(?,?,?,?,?)",
                    new,
                    i,
                    source["content"],
                    source["parent"],
                    source["name"],
                )
            self.queue(new)
        except BaseException:
            self.interrupt(new)
            raise
        return new

    def visible(self, i):
        while i:
            row = self.node(i)
            if row["deleted"] is not None:
                return False
            i = row["parent"]
        return True

    def finish_move(self, i):
        pending = self.one("select * from moves where destination=?", i)
        if not pending:
            return
        # A move becomes a copy if the source has changed or the destination
        # was recycled during upload. Never destroy remote messages here.
        if self.visible(i) and self.visible(pending["source"]):
            self.db.execute(
                """update nodes set deleted=? where id=? and state='ready'
                and content=? and parent=? and name=? and deleted is null""",
                (
                    time.time(),
                    pending["source"],
                    pending["content"],
                    pending["parent"],
                    pending["name"],
                ),
            )
        self.db.execute("delete from moves where destination=?", (i,))

    async def import_tree(self, parent, path):
        pending = [(parent, path)]
        skipped = 0
        while pending:
            target, entry = pending.pop()
            if entry.is_symlink() or entry.is_junction():
                skipped += 1
                continue
            if entry.is_dir():
                if (
                    entry.resolve() == self.home.resolve()
                    or self.home.resolve().is_relative_to(entry.resolve())
                ):
                    raise PermissionError("Refusing recursive profile import")
                folder = await self.add(target, entry.name, True)
                children = await asyncio.to_thread(lambda: list(entry.iterdir()))
                pending.extend((folder, p) for p in reversed(children))
            elif entry.is_file():
                if entry.name.lower() in (
                    "desktop.ini",
                    "thumbs.db",
                ) or entry.name.startswith("~$"):
                    skipped += 1
                    continue
                await self.import_file(target, entry)
            await asyncio.sleep(0)
        return skipped

    async def import_file(self, parent, path):
        if (
            shutil.disk_usage(self.home).free
            < path.stat().st_size + min(path.stat().st_size, self.limit) + 1048576
        ):
            raise OSError("Insufficient staging space")
        i = await self.add(parent, path.name)
        self.run("update nodes set state='importing' where id=?", i)
        self.begin_write(i, "import", path.stat().st_size)
        try:
            await asyncio.to_thread(shutil.copy2, path, self.stage(i))
            if await asyncio.to_thread(digest, path) != await asyncio.to_thread(
                digest, self.stage(i)
            ):
                raise IOError("Source changed during import")
            self.queue(i)
        except BaseException:
            self.interrupt(i)
            raise
        return i

    async def recover_copy(self, i, folder):
        row = self.node(i)
        if row["state"] != "interrupted":
            raise ValueError()
        dest = folder / (i + ".partial")

        def copy():
            with self.stage(i).open("rb") as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)

        await asyncio.to_thread(copy)
        return dest

    def control(self, action, i=None):
        if action == "Clear completed":
            self.run("delete from transfer_queue where status='complete'")
            return
        if action == "Prioritize":
            self.run("update transfer_queue set priority=priority+1 where id=?", i)
            return
        changes = {
            "Pause": ("paused", ("active", "queued")),
            "Resume": ("queued", ("paused", "failed", "cancelled")),
            "Cancel": ("cancelled", ("active", "queued", "failed", "paused")),
        }
        status, allowed = changes[action.removesuffix(" all")]
        if not action.endswith(" all") and not i:
            raise ValueError()
        if action == "Resume all":
            allowed = ("paused",)
        args = [status, *allowed]
        where = "status in (" + ",".join("?" for _ in allowed) + ")"
        if i:
            where += " and id=?"
            args.append(i)
        self.run(f"update transfer_queue set status=? where {where}", *args)

    def active(self, i):
        return (
            self.one("select status from transfer_queue where id=?", i)[0] == "active"
        )

    async def process(self, i):
        if not self.run(
            "update transfer_queue set status='active',error=null where id=? and status in ('queued','failed')",
            i,
        ).rowcount:
            return
        try:
            self.progress[i] = "Hashing"
            await self.upload(i)
        except Exception as e:
            self.run(
                "update transfer_queue set status='failed',error=? where id=? and status='active'",
                type(e).__name__,
                i,
            )
            raise

        finally:
            self.progress.pop(i, None)
            if hasattr(self.remote, "on_upload"):
                self.remote.on_upload = None

    async def verify_part(self, item, part):
        if hasattr(self.remote, "invalidate"):
            self.remote.invalidate()
        actual = hashlib.sha256()
        hashes = json.loads(part["blocks"])
        for b, (_, count) in enumerate(split(part["length"], BLOCK)):
            data = await self.remote_block(item, part, b, count, hashes[b])
            actual.update(data)
        if actual.hexdigest() != part["hash"]:
            raise IntegrityError("Part checksum mismatch")

    async def verify_remote(self, i):
        item = self.node(i)
        if item["dir"] or item["state"] != "ready":
            raise ValueError("Select a synchronized file")
        size = 0
        for part in self.db.execute(
            "select * from file_parts where content=? order by n", (item["content"],)
        ).fetchall():
            if part["start"] != size:
                raise IOError("Missing part")
            await self.verify_part(item, part)
            size += part["length"]
        if size != item["size"]:
            raise IOError("Incomplete remote file")

    async def upload(self, i):
        item = self.node(i)
        src = self.stage(i)
        size = item["size"]
        if src.stat().st_size != size:
            raise IOError("Staging size changed")
        full = await asyncio.to_thread(digest, src)
        if item["hash"] and item["hash"] != full:
            raise IOError("Staging changed")
        if not self.active(i):
            return
        self.run("update nodes set hash=? where id=?", full, i)
        same = self.one(
            "select content,id from nodes where state='ready' and deleted is null and size=? and hash=? and channel=? and encrypted=? and id!=?",
            size,
            full,
            item["channel"],
            item["encrypted"],
            i,
        )
        ch = self.channel(item["channel"])
        cipher = self.cipher if item["encrypted"] else None
        cap = self.one("select limit_bytes from transfer_queue where id=?", i)[0]
        if cipher:
            cap = cap // (BLOCK + 28) * BLOCK or cap - 28
        tmp = self.home / "temp" / i
        if same:
            try:
                await self.verify_remote(same["id"])
            except (FileNotFoundError, InvalidTag, IntegrityError):
                same = None
        if same:
            self.run("update nodes set content=? where id=?", same[0], i)
        else:
            edit = self.one("select generation from edits where id=?", i)
            generation = edit[0] if edit else i
            self.run(
                "update nodes set content=?,state='staged' where id=?", generation, i
            )
            item = self.node(i)
            for n, (start, length) in enumerate(split(size, cap)):
                if (
                    self.one("select status from transfer_queue where id=?", i)[0]
                    != "active"
                ):
                    return
                previous = self.one(
                    "select * from file_parts where content=? and n=?", generation, n
                )
                if previous:
                    try:
                        await self.verify_part(item, previous)
                        continue
                    except (FileNotFoundError, InvalidTag, IntegrityError):
                        self.run(
                            "delete from file_parts where content=? and n=?",
                            generation,
                            n,
                        )
                part_label = f"{n + 1}/{(size + cap - 1) // cap}"
                self.progress[i] = f"Preparing {part_label}"
                check, blocks = await asyncio.to_thread(
                    prepare, src, tmp, start, length, cipher, generation, n
                )
                name = (
                    uid() + ".bin"
                    if cipher
                    else item["name"] + (f".part{n + 1:03}" if size > cap else "")
                )
                if not self.active(i):
                    return
                started = time.monotonic()

                def report(done, total):
                    rate = done / max(0.01, time.monotonic() - started)
                    eta = int((total - done) / rate) if rate else 0
                    self.progress[i] = (
                        f"{part_label} · {done * 100 // max(1, total)}% · {rate / 1048576:.1f} MiB/s · {eta}s"
                    )

                if hasattr(self.remote, "on_upload"):
                    self.remote.on_upload = report
                self.progress[i] = f"Sending {part_label}"
                msg = await self.remote.put(ch, tmp, name)
                if hasattr(self.remote, "on_upload"):
                    self.remote.on_upload = None
                self.progress[i] = f"Verifying {part_label}"
                actual = hashlib.sha256()
                for pos, count in split(tmp.stat().st_size, BLOCK):
                    actual.update(await self.remote.read(ch, msg, pos, count))
                if actual.hexdigest() != await asyncio.to_thread(digest, tmp):
                    raise IOError("Remote verification failed")
                with self.db:
                    self.db.execute(
                        "insert into file_parts values(?,?,?,?,?,?,?)",
                        (generation, n, start, length, msg, check, json.dumps(blocks)),
                    )
                    self.db.execute(
                        "update transfer_queue set progress=? where id=?",
                        (start + length, i),
                    )
                tmp.unlink()
        if not self.active(i):
            return
        if full != await asyncio.to_thread(digest, src):
            raise IOError("Staging modified")
        if not self.active(i):
            return
        self.progress[i] = "Backing up index"
        self.run("update nodes set state='verified' where id=?", i)
        await self.backup()
        if not self.active(i):
            return
        with self.db:
            self.db.execute("delete from edits where id=?", (i,))
            self.db.execute("update nodes set state='ready' where id=?", (i,))
            self.finish_move(i)
            self.db.execute(
                "update transfer_queue set status='complete', progress=? where id=?",
                (size, i),
            )
        try:
            src.unlink(missing_ok=True)
        except OSError:
            pass  # Completion is already committed. Keep the redundant staging copy.

    async def backup(self):
        async with self.backup_lock:
            ch = await self.ensure("index", "SaboDrive_Index")
            revision = self.one("select current from revisions")[0]
            data = {"version": 1}
            for table, where in [
                ("channels", "1"),
                ("nodes", "state in ('ready','verified')"),
                (
                    "file_parts",
                    "content in (select content from nodes where state in ('ready','verified'))",
                ),
            ]:
                data[table] = [
                    list(r)
                    for r in self.db.execute(f"select * from {table} where {where}")
                ]
            # Snapshots keep the previous synchronized version visible until
            # every block of the replacement has passed remote verification.
            pending = {
                r["previous"]: r
                for r in self.db.execute(
                    "select edits.previous,nodes.* from edits join nodes using(id) where state!='verified'"
                )
            }
            for record in data["nodes"]:
                old = pending.get(record[0])
                if old:
                    record[0], record[1], record[2], record[7] = (
                        old["id"],
                        old["parent"],
                        old["name"],
                        old["deleted"],
                    )
            nonce = os.urandom(12)
            blob = nonce + self.cipher.encrypt(
                nonce, json.dumps(data).encode(), b"SaboDrive/v1"
            )
            if len(blob) > 256 * 1024**2:
                raise ValueError("Index exceeds restore limit")
            path = self.home / "temp" / "snapshot.enc"
            path.write_bytes(blob)
            msg = await self.remote.put(ch, path, "SaboDrive.enc")
            if blob != await self.remote.read(ch, msg, 0, len(blob)):
                raise IOError("Index verification failed")
            path.replace(self.home / "snapshot.enc")
            self.run("update revisions set saved=?", revision)
            return msg

    def restore(self, blob, key=None):
        if self.one("select 1 from channels") or self.one(
            "select 1 from nodes where id!='root'"
        ):
            raise ValueError("Restore only into empty profile")
        if key is None:
            key = self.key
        if len(key) != 32 or len(blob) > 256 * 1024**2:
            raise ValueError()
        cipher = AESGCM(key)
        data = json.loads(cipher.decrypt(blob[:12], blob[12:], b"SaboDrive/v1"))
        validate_index(data, BLOCK)
        with self.db:
            self.db.execute(
                "insert or replace into settings values('restored_key',?)",
                (protect(key.hex()),),
            )
            self.db.execute("pragma defer_foreign_keys=on")
            self.db.execute("delete from nodes")
            for table, width in [("channels", 5), ("nodes", 13), ("file_parts", 7)]:
                self.db.executemany(
                    f"insert into {table} values({','.join('?' * width)})", data[table]
                )
            self.db.execute("update nodes set state='ready'")
            for row in self.db.execute("select * from nodes where id!='root'"):
                validate(row["name"])
                for k in ["id", "content"]:
                    if len(row[k]) != 32 or any(
                        c not in "0123456789abcdef" for c in row[k]
                    ):
                        raise ValueError()
                seen = set()
                p = row
                while p["id"] != "root":
                    if p["id"] in seen:
                        raise ValueError()
                    seen.add(p["id"])
                    p = self.node(p["parent"])
                    if not p["dir"]:
                        raise ValueError()
                if row["dir"]:
                    continue
                size = 0
                for n, part in enumerate(
                    self.db.execute(
                        "select * from file_parts where content=? order by n",
                        (row["content"],),
                    )
                ):
                    if (
                        part["n"] != n
                        or part["start"] != size
                        or part["length"] <= 0
                        or len(json.loads(part["blocks"]))
                        != (part["length"] + BLOCK - 1) // BLOCK
                    ):
                        raise ValueError()
                    size += part["length"]
                if size != row["size"]:
                    raise ValueError()
            if not self.node("root")["dir"]:
                raise ValueError()
            self.db.execute("update revisions set saved=current")
        self.key = key
        self.cipher = cipher

    def evict(self, limit):
        total = self.one(
            "select coalesce(sum(size),0) from cache_blocks where pinned=0"
        )[0]
        if total <= limit:
            return
        for key, size in self.db.execute(
            "select k,size from cache_blocks where pinned=0 order by used"
        ).fetchall():
            if total <= limit:
                break
            (self.home / "cache" / key).unlink(missing_ok=True)
            self.run("delete from cache_blocks where k=?", key)
            total -= size

    async def block(self, item, part, b):
        key = f"{item['content']}-{part['n']}-{b}"
        path = self.home / "cache" / key
        expected = json.loads(part["blocks"])[b]
        pinned = self.home / "offline" / item["id"]
        if pinned.is_file():
            with pinned.open("rb") as f:
                f.seek(part["start"] + b * BLOCK)
                data = f.read(min(BLOCK, part["length"] - b * BLOCK))
            if sha(data) == expected:
                return data
            pinned.rename(pinned.with_name(uid() + ".damaged"))
        if path.exists():
            data = path.read_bytes()
            if sha(data) == expected:
                self.run("update cache_blocks set used=? where k=?", time.time(), key)
                return data
        if key in self.reads:
            return await asyncio.shield(self.reads[key])

        async def fetch():
            count = min(BLOCK, part["length"] - b * BLOCK)
            data = await self.remote_block(item, part, b, count, expected)
            if self.cache >= count:
                try:
                    self.store_cache(path, key, count, data)
                except OSError:
                    pass
            return data

        task = self.reads[key] = asyncio.create_task(fetch())

        def finished(t):
            self.reads.pop(key, None)
            if not t.cancelled():
                t.exception()

        task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def remote_block(self, item, part, b, count, expected):
        extra = 28 if item["encrypted"] else 0
        data = await self.remote.read(
            self.channel(item["channel"]),
            part["msg"],
            b * (BLOCK + extra),
            count + extra,
        )
        if extra:
            data = self.cipher.decrypt(
                data[:12], data[12:], f"{item['content']}:{part['n']}:{b}".encode()
            )
        if len(data) != count or sha(data) != expected:
            raise IntegrityError("Damaged remote block")
        return data

    def store_cache(self, path, key, count, data):
        path.write_bytes(data)
        self.run(
            "insert or replace into cache_blocks values(?,?,?,0)",
            key,
            count,
            time.time(),
        )
        self.evict(self.cache)

    async def read(self, i, pos, count):
        item = self.node(i)
        if pos < 0 or count < 0:
            raise ValueError()
        if item["state"] != "ready":
            with self.stage(i).open("rb") as f:
                f.seek(pos)
                return f.read(count)
        end = min(item["size"], pos + count)
        out = bytearray()
        while pos < end:
            part = self.one(
                "select * from file_parts where content=? and start<=? and start+length>? order by n desc limit 1",
                item["content"],
                pos,
                pos,
            )
            if not part:
                raise IOError("Missing part")
            b, offset = divmod(pos - part["start"], BLOCK)
            data = (await self.block(item, part, b))[offset : offset + end - pos]
            if not data:
                raise IOError()
            out.extend(data)
            pos += len(data)
        return bytes(out)

    def stop_reading(self, i):
        self.sequence.pop(i, None)
        task = self.ahead.pop(i, None)
        if task:
            task.cancel()

    async def stream(self, i, pos, count):
        # A new seek invalidates queued read-ahead, while a shared in-flight block
        # may still be needed by another reader.
        last, window = self.sequence.get(i, (-1, 0))
        if pos != last:
            self.stop_reading(i)
            window = 0
        elif count:
            window = min(4, window + 1)
        result = await self.read(i, pos, count)
        end = pos + len(result)
        self.sequence[i] = (end, window)
        item = self.node(i)
        if (
            window
            and self.cache >= 2 * BLOCK
            and item["state"] == "ready"
            and i not in self.ahead
            and end < item["size"]
            and not (self.home / "offline" / i).is_file()
        ):

            async def fill():
                try:
                    for n in range(min(window, self.cache // BLOCK - 1)):
                        offset = end + n * BLOCK
                        if offset >= item["size"]:
                            break
                        await self.read(i, offset, min(BLOCK, item["size"] - offset))
                        await asyncio.sleep(0)
                except Exception:
                    # Interactive reads report failures if the data is requested.
                    return
                finally:
                    if self.ahead.get(i) is asyncio.current_task():
                        self.ahead.pop(i, None)

            self.ahead[i] = asyncio.create_task(fill())
        return result

    async def stop_reads(self):
        pending = list(self.ahead.values()) + list(self.reads.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.sequence.clear()

    async def pin(self, i, release=False):
        async with self.pin_lock:
            queue = [i]
            while queue:
                current = queue.pop()
                item = self.node(current)
                if item["dir"]:
                    queue.extend(row["id"] for row in self.children(current))
                    continue
                path = self.home / "offline" / current
                if release:
                    path.unlink(missing_ok=True)
                elif item["state"] != "ready":
                    raise ValueError("Transfer incomplete")
                elif not path.exists():
                    if shutil.disk_usage(self.home).free < item["size"] + 1048576:
                        raise OSError("Insufficient offline space")
                    await self.download(current, path)
                await asyncio.sleep(0)

    async def download(self, i, path):
        if path.exists():
            raise FileExistsError()
        item = self.node(i)
        tmp = path.with_name(uid() + ".tmp")
        try:
            with tmp.open("xb") as f:
                for pos, count in split(item["size"], BLOCK):
                    f.write(await self.read(i, pos, count))
                    await asyncio.sleep(0)
            if await asyncio.to_thread(digest, tmp) != item["hash"]:
                raise IOError("Checksum mismatch")
            os.utime(tmp, (time.time(), item["modified"]))
            tmp.rename(path)
        finally:
            tmp.unlink(missing_ok=True)
