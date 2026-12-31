from telethon import TelegramClient, errors, functions, types
from telethon.sessions import StringSession

from local import load_secret, save_secret


class Telegram:
    def __init__(self, path, credentials=None):
        self.last_message = None
        self.path = path
        self.data = credentials or load_secret(path)
        self.client = TelegramClient(
            StringSession(self.data.get("session")),
            int(self.data["id"]),
            self.data["hash"],
            receive_updates=False,
            flood_sleep_threshold=0,
            request_retries=1,
        )

    async def connect(self):
        await self.client.connect()
        return await self.client.is_user_authorized()

    async def request(self, phone):
        self.phone = phone
        self.code = await self.client.send_code_request(phone)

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

    async def create(self, title, marker):
        result = await self.client(
            functions.channels.CreateChannelRequest(title, marker, broadcast=True)
        )
        ch = result.chats[0]
        if ch.username or not ch.creator:
            raise PermissionError()
        return ch.id, ch.access_hash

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

    async def rename(self, ch, title):
        await self.client(
            functions.channels.EditTitleRequest(await self.peer(ch), title)
        )

    async def put(self, ch, path, name):
        peer = await self.peer(ch)
        upload = await self.client.upload_file(path, file_name=name, part_size_kb=512)
        message = await self.client.send_file(
            peer,
            upload,
            force_document=True,
            attributes=[types.DocumentAttributeFilename(name)],
            allow_cache=False,
        )
        if not message.document or message.document.size != path.stat().st_size:
            raise OSError("Remote size mismatch")
        return message.id

    def invalidate(self):
        self.last_message = None

    async def read(self, ch, msg, start, count):
        try:
            return await self._read(ch, msg, start, count)
        except errors.FileReferenceExpiredError:
            self.invalidate()
            return await self._read(ch, msg, start, count)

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
