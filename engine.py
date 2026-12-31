import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from local import database, uid, validate

BLOCK = 524288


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
        self.cipher = AESGCM(key)
        self.limit = limit
        self.cache = cache
        self.lock = asyncio.Lock()
        self.backup_lock = asyncio.Lock()
        self.reads = {}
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
        self.run("update nodes set parent=?,name=? where id=?", parent, name, i)
        if parent == "root" and item["dir"] and not item["encrypted"]:
            await self.remote.rename(self.channel(item["channel"]), name)
            self.run("update channels set title=? where id=?", name, item["channel"])

    def recycle(self, i, restore=False):
        if i == "root":
            raise PermissionError()
        self.run(
            "update nodes set deleted=? where id=?", None if restore else time.time(), i
        )

    def stage(self, i):
        return self.home / "staging" / i

    def queue(self, i):
        info = self.stage(i).stat()
        with self.db:
            self.db.execute(
                "update nodes set size=?,modified=?,state='staged' where id=? and state='writing'",
                (info.st_size, info.st_mtime, i),
            )
            self.db.execute(
                "insert into transfer_queue values(?,'queued',0,0,null,?)",
                (i, self.limit),
            )

    async def import_file(self, parent, path):
        if (
            shutil.disk_usage(self.home).free
            < path.stat().st_size + min(path.stat().st_size, self.limit) + 1048576
        ):
            raise OSError("Insufficient staging space")
        i = await self.add(parent, path.name)
        await asyncio.to_thread(shutil.copy2, path, self.stage(i))
        if await asyncio.to_thread(digest, path) != await asyncio.to_thread(
            digest, self.stage(i)
        ):
            raise IOError("Source changed during import")
        self.queue(i)
        return i

    async def process(self, i):
        self.run("update transfer_queue set status='active',error=null where id=?", i)
        try:
            await self.upload(i)
        except Exception as e:
            self.run(
                "update transfer_queue set status='failed',error=? where id=?",
                type(e).__name__,
                i,
            )
            raise

    async def upload(self, i):
        item = self.node(i)
        src = self.stage(i)
        size = item["size"]
        if src.stat().st_size != size:
            raise IOError("Staging size changed")
        full = await asyncio.to_thread(digest, src)
        if item["hash"] and item["hash"] != full:
            raise IOError("Staging changed")
        self.run("update nodes set hash=? where id=?", full, i)
        same = self.one(
            "select content from nodes where state='ready' and size=? and hash=? and channel=? and encrypted=? and id!=?",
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
            self.run("update nodes set content=? where id=?", same[0], i)
        else:
            for n, (start, length) in enumerate(split(size, cap)):
                if (
                    self.one("select status from transfer_queue where id=?", i)[0]
                    != "active"
                ):
                    return
                if self.one("select msg from file_parts where content=? and n=?", i, n):
                    continue
                check, blocks = await asyncio.to_thread(
                    prepare, src, tmp, start, length, cipher, i, n
                )
                name = (
                    uid() + ".bin"
                    if cipher
                    else item["name"] + (f".part{n + 1:03}" if size > cap else "")
                )
                msg = await self.remote.put(ch, tmp, name)
                actual = hashlib.sha256()
                for pos, count in split(tmp.stat().st_size, BLOCK):
                    actual.update(await self.remote.read(ch, msg, pos, count))
                if actual.hexdigest() != await asyncio.to_thread(digest, tmp):
                    raise IOError("Remote verification failed")
                with self.db:
                    self.db.execute(
                        "insert into file_parts values(?,?,?,?,?,?,?)",
                        (i, n, start, length, msg, check, json.dumps(blocks)),
                    )
                    self.db.execute(
                        "update transfer_queue set progress=? where id=?",
                        (start + length, i),
                    )
                tmp.unlink()
        if full != await asyncio.to_thread(digest, src):
            raise IOError("Staging modified")
        self.run("update nodes set state='verified' where id=?", i)
        await self.backup()
        with self.db:
            self.db.execute("update nodes set state='ready' where id=?", (i,))
            self.db.execute(
                "update transfer_queue set status='complete', progress=? where id=?",
                (size, i),
            )
        src.unlink(missing_ok=True)

    async def backup(self):
        async with self.backup_lock:
            ch = await self.ensure("index", "SaboDrive_Index")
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
            nonce = os.urandom(12)
            blob = nonce + self.cipher.encrypt(
                nonce, json.dumps(data).encode(), b"SaboDrive/v1"
            )
            path = self.home / "temp" / "snapshot.enc"
            path.write_bytes(blob)
            msg = await self.remote.put(ch, path, "SaboDrive.enc")
            if blob != await self.remote.read(ch, msg, 0, len(blob)):
                raise IOError("Index verification failed")
            path.replace(self.home / "snapshot.enc")
            return msg

    def restore(self, blob):
        if self.one("select 1 from channels") or self.one(
            "select 1 from nodes where id!='root'"
        ):
            raise ValueError("Restore only into empty profile")
        data = json.loads(self.cipher.decrypt(blob[:12], blob[12:], b"SaboDrive/v1"))
        if data["version"] != 1:
            raise ValueError()
        with self.db:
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

    def evict(self, limit):
        total = self.one(
            "select coalesce(sum(size),0) from cache_blocks where pinned=0"
        )[0]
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
        if path.exists():
            data = path.read_bytes()
            if sha(data) == expected:
                self.run("update cache_blocks set used=? where k=?", time.time(), key)
                return data
        if key in self.reads:
            return await asyncio.shield(self.reads[key])

        async def fetch():
            extra = 28 if item["encrypted"] else 0
            count = min(BLOCK, part["length"] - b * BLOCK)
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
                raise IOError("Damaged remote block")
            if self.cache >= count:
                path.write_bytes(data)
                self.run(
                    "insert or replace into cache_blocks values(?,?,?,0)",
                    key,
                    count,
                    time.time(),
                )
                self.evict(self.cache)
            return data

        task = self.reads[key] = asyncio.create_task(fetch())
        task.add_done_callback(lambda _: self.reads.pop(key, None))
        return await asyncio.shield(task)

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
