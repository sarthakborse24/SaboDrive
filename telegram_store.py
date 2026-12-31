import asyncio
import math
import time
from functools import wraps

from telethon import TelegramClient, errors, functions, types
from telethon.sessions import StringSession

from local import load_secret, save_secret


def guarded(method):
    @wraps(method)
    async def call(self, *args, **kwargs):
        wait = math.ceil(self.until - time.time())
        if wait > 0:
            raise errors.FloodWaitError(None, wait)
        try:
            return await method(self, *args, **kwargs)
        except errors.FloodWaitError as e:
            self.until = max(self.until, time.time() + max(e.seconds, 1))
            save_secret(self.wait_path, self.until)
            raise

    return call


class Telegram:
    def __init__(self, path, credentials=None):
        self.on_upload = None
        self.last_message = None
        self.path = path
        self.wait_path = path.with_name("wait.enc")
        self.until = load_secret(self.wait_path) if self.wait_path.exists() else 0
        self.code = None
        self.data = credentials or load_secret(path)
        self.client = TelegramClient(
            StringSession(self.data.get("session")),
            int(self.data["id"]),
            self.data["hash"],
            receive_updates=False,
            flood_sleep_threshold=0,
            request_retries=1,
        )

    @guarded
    async def connect(self):
        await self.client.connect()
        return await self.client.is_user_authorized()

    @guarded
    async def request(self, phone):
        self.phone = phone
        self.code = await self.client.send_code_request(phone)
        self.next_code = time.monotonic() + (self.code.timeout or 0)

    @guarded
    async def resend(self):
        if not self.code or not self.code.next_type:
            raise PermissionError("Resend unavailable")
        if time.monotonic() < self.next_code:
            raise TimeoutError("Resend countdown")
        self.code = await self.client(
            functions.auth.ResendCodeRequest(self.phone, self.code.phone_code_hash)
        )
        self.next_code = time.monotonic() + (self.code.timeout or 0)

    @guarded
    async def login(self, code=None, password=None):
        try:
            if password:
                await self.client.sign_in(password=password)
            else:
                await self.client.sign_in(
                    self.phone, code, phone_code_hash=self.code.phone_code_hash
                )
        except errors.SessionPasswordNeededError:
            return False
        if not await self.client.is_user_authorized():
            raise PermissionError()
        self.data["session"] = self.client.session.save()
        save_secret(self.path, self.data)
        return True

    @guarded
    async def limit(self, premium):
        result = await self.client(functions.help.GetAppConfigRequest(0))
        key = "upload_max_fileparts_" + ("premium" if premium else "default")
        for item in result.config.value:
            if item.key == key:
                return min(
                    3900000000 if premium else 1900000000,
                    int(item.value.value) * 524288 - 524288,
                )
        return 1900000000

    @guarded
    async def create(self, title, marker):
        result = await self.client(
            functions.channels.CreateChannelRequest(title, marker, broadcast=True)
        )
        ch = result.chats[0]
        if ch.username or not ch.creator:
            raise PermissionError()
        return ch.id, ch.access_hash

    @guarded
    async def peer(self, ch):
        peer = types.InputChannel(ch["peer"], ch["token"])
        info = await self.client(functions.channels.GetFullChannelRequest(peer))
        channel = next(c for c in info.chats if c.id == peer.channel_id)
        if (
            info.full_chat.about != ch["marker"]
            or channel.username
            or not channel.creator
            or info.full_chat.participants_count != 1
        ):
            raise PermissionError("Managed private channel verification failed")
        return types.InputPeerChannel(ch["peer"], ch["token"])

    @guarded
    async def rename(self, ch, title):
        await self.client(
            functions.channels.EditTitleRequest(await self.peer(ch), title)
        )

    @guarded
    async def put(self, ch, path, name):
        peer = await self.peer(ch)
        upload = await self.client.upload_file(
            path,
            file_name=name,
            part_size_kb=512,
            progress_callback=self.on_upload if name != "SaboDrive.enc" else None,
        )
        message = await self.client.send_file(
            peer,
            upload,
            force_document=True,
            caption="SaboDrive/v1",
            parse_mode=None,
            attributes=[types.DocumentAttributeFilename(name)],
            allow_cache=False,
        )
        if not message.document or message.document.size != path.stat().st_size:
            raise OSError("Remote size mismatch")
        return message.id

    @guarded
    async def incoming(self, ch, after):
        peer = await self.peer(ch)
        rows = []
        last = after
        async for message in self.client.iter_messages(
            peer, min_id=after, reverse=True, limit=100
        ):
            last = max(last, message.id)
            if not message.document or message.message == "SaboDrive/v1":
                continue
            rows.append(
                (
                    message.id,
                    message.file.name,
                    message.document.size,
                    message.date.timestamp(),
                )
            )
        return last, rows

    def invalidate(self):
        self.last_message = None

    @guarded
    async def read(self, ch, msg, start, count):
        for attempt in range(3):
            try:
                return await self._read(ch, msg, start, count)
            except errors.FileReferenceExpiredError:
                if attempt:
                    raise
                self.invalidate()
            except (ConnectionError, TimeoutError, errors.ServerError):
                if attempt == 2:
                    raise
                await asyncio.sleep(2**attempt)
                if self.until > time.time():
                    raise errors.FloodWaitError(
                        None, math.ceil(self.until - time.time())
                    )

    async def _read(self, ch, msg, start, count):
        peer = types.InputPeerChannel(ch["peer"], ch["token"])
        if self.last_message and self.last_message[:2] == (ch["peer"], msg):
            message = self.last_message[2]
        else:
            message = await self.client.get_messages(peer, ids=msg)
            self.last_message = (ch["peer"], msg, message)
        if not message or not message.document:
            raise FileNotFoundError("Missing document")
        unit = 524288
        skip = start % unit
        buf = bytearray()
        async for block in self.client.iter_download(
            message,
            offset=start - skip,
            request_size=unit,
            limit=(skip + count + unit - 1) // unit,
        ):
            buf.extend(block)
        return bytes(buf[skip : skip + count])
