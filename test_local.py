import asyncio

from local import Mock, database, load_secret, save_secret


def test_local(tmp_path):
    db = database(tmp_path)
    assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
    db.close()
    key = tmp_path / "test.enc"
    data = {"session": "test-only-secret-material"}
    save_secret(key, data)
    assert b"test-only-secret-material" not in key.read_bytes()
    assert load_secret(key) == data

    async def check():
        remote = Mock(tmp_path / "mock")
        ch = {"peer": (await remote.create("a", "b"))[0]}
        msg = await remote.put(ch, key, "test")
        assert await remote.read(ch, msg, 2, 7) == key.read_bytes()[2:9]

    asyncio.run(check())
