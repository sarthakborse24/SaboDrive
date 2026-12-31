import asyncio
import base64
import json
import os
import shutil
import sqlite3
import subprocess
from collections import Counter
from pathlib import Path

from local import uid, validate


def info(row):
    return dict(
        id=row["id"],
        name=row["name"],
        dir=bool(row["dir"]),
        size=row["size"],
        created=int((row["created"] + 11644473600) * 1e7),
        modified=int((row["modified"] + 11644473600) * 1e7),
    )


class Mount:
    def __init__(self, drive):
        self.d = drive
        self.handles = Counter()
        self.proc = None
        self.stop = drive.home / (uid() + ".stop")

    def resolve(self, path):
        row = self.d.node("root")
        for name in path.strip("\\").split("\\") if path.strip("\\") else []:
            row = self.d.one(
                "select * from nodes where parent=? and fold(name)=? and deleted is null",
                row["id"],
                validate(name).casefold(),
            )
            if not row:
                raise FileNotFoundError()
        return row

    async def dispatch(self, op, id=None, path=None, **kwargs):
        try:
            return await self._request(op, id, path, **kwargs)
        except Exception:
            if id and op in (
                "overwrite",
                "resize",
                "write",
                "append",
                "flush",
                "close",
            ):
                self.d.interrupt(id)
            raise

    async def _request(
        self, op, id=None, path=None, offset=0, length=0, data=None, flag=False
    ):
        d = self.d
        if op in ("rename", "create"):
            directory, _, name = path.rpartition("\\")
            parent = self.resolve(directory)["id"]
            if op == "create":
                if name.lower() in ("desktop.ini", "thumbs.db") or name.startswith(
                    "~$"
                ):
                    raise PermissionError()
                id = await d.add(parent, name, flag)
                if not flag:
                    d.begin_write(id, "explorer")
                    try:
                        d.stage(id).touch(exist_ok=False)
                    except OSError:
                        d.interrupt(id)
                        raise
            else:
                await d.move(id, parent, name)
        if op in ("lookup", "open"):
            id = self.resolve(path)["id"]
        row = d.node(id)
        if op in ("open", "create"):
            self.handles[id] += 1
        if op == "list":
            return dict(items=[info(x) for x in d.children(id)])
        if op == "read":
            return dict(
                data=base64.b64encode(await d.stream(id, offset, length)).decode()
            )
        if op in ("check", "delete"):
            if d.children(id):
                return dict(error="nonempty")
            if op == "delete":
                d.recycle(id)
        if op == "close":
            self.handles[id] -= 1
            if self.handles[id] == 0:
                del self.handles[id]
                d.stop_reading(id)
                if row["state"] == "writing" and not row["deleted"]:
                    d.queue(id)
                elif row["state"] == "writing":
                    d.interrupt(id)
        if op == "overwrite":
            op = "resize"
            offset = 0
            flag = False
        if op in ("resize", "write", "append", "flush", "time"):
            if row["state"] == "ready" and op in ("write", "append", "resize"):
                if op == "resize" and flag and offset >= row["size"]:
                    return info(row)
                await d.edit(id, truncate=op == "resize" and offset == 0)
                row = d.node(id)
            if row["state"] != "writing":
                if op in ("flush", "time"):
                    return info(row)
                raise PermissionError()
            with d.stage(id).open("r+b") as f:
                if op == "append":
                    offset = row["size"]
                if op in ("append", "write"):
                    raw = base64.b64decode(data, validate=True)
                    if flag:
                        raw = raw[: max(0, row["size"] - offset)]
                    if offset + len(raw) - row["size"] > shutil.disk_usage(d.home).free:
                        raise OSError()
                    f.seek(offset)
                    length = f.write(raw)
                elif op == "resize" and (not flag or offset < row["size"]):
                    if offset - row["size"] > shutil.disk_usage(d.home).free:
                        raise OSError()
                    f.truncate(offset)
                elif op == "flush":
                    os.fsync(f.fileno())
            if op == "time" and offset:
                stamp = offset / 1e7 - 11644473600
                os.utime(d.stage(id), (stamp, stamp))
            stat = d.stage(id).stat()
            d.run(
                "update nodes set size=?,modified=? where id=?",
                stat.st_size,
                stat.st_mtime,
                id,
            )
            return dict(**info(d.node(id)), data=str(length))
        return info(row)

    async def serve(self):
        p = self.proc
        while line := await asyncio.to_thread(p.stdout.readline):
            try:
                response = await self.dispatch(**json.loads(line))
            except FileNotFoundError:
                response = dict(error="missing")
            except (FileExistsError, sqlite3.IntegrityError):
                response = dict(error="exists")
            except PermissionError:
                response = dict(error="denied")
            except ValueError:
                response = dict(error="invalid")
            except Exception:
                response = dict(error="io")
            await asyncio.to_thread(
                p.stdin.write, json.dumps(response).encode() + b"\n"
            )
            p.stdin.flush()

    async def start(self, letter, label="SaboDrive", capacity=1024**4):
        if self.proc and self.proc.poll() is None:
            raise RuntimeError("Already mounted")
        if (
            len(letter) != 1
            or letter not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            or os.path.exists(letter + ":\\")
        ):
            raise ValueError("Drive letter unavailable")
        exe = (
            Path(__file__).parent
            / "drive"
            / "bin"
            / "Release"
            / "net10.0-windows"
            / "Drive.exe"
        )
        for candidate in [
            Path(__file__).parent / "host" / "Drive.exe",
            Path(__file__).parent / "build" / "host" / "Drive.exe",
        ]:
            if candidate.exists():
                exe = candidate
                break
        self.stop.unlink(missing_ok=True)
        self.proc = subprocess.Popen(
            [
                str(exe),
                letter + ":",
                validate(label),
                str(capacity),
                str(os.getpid()),
                str(self.stop),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.task = asyncio.create_task(self.serve())
        if (await asyncio.to_thread(self.proc.stderr.readline)).strip() != b"MOUNTED":
            self.stop.touch()
            raise RuntimeError("Check WinFsp installation and drive letter")

    async def unmount(self):
        if self.proc:
            self.stop.touch()
            await asyncio.to_thread(self.proc.wait, 30)
            await self.task
            self.stop.unlink(missing_ok=True)
            self.proc = None
