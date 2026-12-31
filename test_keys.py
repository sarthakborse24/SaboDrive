import asyncio
import json
import os

import pytest
from cryptography.exceptions import InvalidTag

from engine import Drive
from keys import export_key, load_key
from local import Mock


def test_key_envelope(tmp_path):
    secret = os.urandom(32)
    file = tmp_path / "safe.key"
    password = "example passphrase"
    export_key(file, secret, password)
    assert secret not in file.read_bytes()
    assert load_key(file, password) == secret
    with pytest.raises(InvalidTag):
        load_key(file, "wrong passphrase")
    with pytest.raises(FileExistsError):
        export_key(file, secret, password)
    blob = file.read_bytes()
    file.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
    with pytest.raises(InvalidTag):
        load_key(file, password)
    file.write_text(secret.hex())
    assert load_key(file, "") == secret


def test_restore_rollback(tmp_path):
    async def run():
        mock = Mock(tmp_path / "mock")
        key = os.urandom(32)
        source = Drive(tmp_path / "original", mock, key)
        folder = await source.add("root", "Private", True, True)
        local = tmp_path / "example.txt"
        local.write_bytes(b"contents")
        i = await source.import_file(folder, local)
        await source.process(i)
        blob = (source.home / "snapshot.enc").read_bytes()
        aad = b"SaboDrive/v1"
        target = Drive(tmp_path / "new", mock, bytes(32))
        for table, index, column, bad in [
            ("nodes", 0, 2, "bad"),
            ("nodes", 2, 2, "../escape"),
            ("nodes", 2, 8, 0),
            ("file_parts", 0, 4, -1),
            ("file_parts", 0, 6, '["bad"]'),
            ("channels", 0, 4, "bad"),
            ("file_parts", 0, 2, 3),
        ]:
            data = json.loads(source.cipher.decrypt(blob[:12], blob[12:], aad))
            data[table][index][column] = bad
            nonce = os.urandom(12)
            altered = nonce + source.cipher.encrypt(
                nonce, json.dumps(data).encode(), aad
            )
            with pytest.raises(ValueError):
                target.restore(altered, key)
            assert target.key == bytes(32)
            assert target.children("root") == []
            assert not target.one("select 1 from settings where k='restored_key'")
        target.restore(blob, key)
        target.db.close()
        target = Drive(tmp_path / "new", mock, bytes(32))
        assert await target.read(i, 0, 8) == b"contents"
        target.db.close()
        source.db.close()

    asyncio.run(run())
