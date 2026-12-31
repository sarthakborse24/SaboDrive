"""Validate authenticated snapshots before allowing any remote operations."""

import math
import re

from local import validate


def require(condition):
    if not condition:
        raise ValueError("Invalid SaboDrive snapshot")


def uuid(value):
    return isinstance(value, str) and bool(re.fullmatch("[a-f0-9]{32}", value))


def checksum(value):
    return isinstance(value, str) and bool(re.fullmatch("[a-f0-9]{64}", value))


def validate_index(data, block):
    import json

    require(data["version"] == 1)
    channels = set()
    peers = set()
    for key, title, peer, token, marker in data["channels"]:
        require(key in ("index", "root") or uuid(key))
        require(
            type(peer) is int and peer > 0 and peer not in peers and type(token) is int
        )
        require(re.fullmatch("SaboDrive/v1/[a-f0-9]{32}", marker))
        validate(title)
        channels.add(key)
        peers.add(peer)
    require("index" in channels)
    nodes = {row[0]: row for row in data["nodes"]}
    require("root" in nodes)
    contents = {}
    for (
        i,
        parent,
        name,
        folder,
        ch,
        created,
        modified,
        deleted,
        encrypted,
        state,
        size,
        digest,
        content,
    ) in data["nodes"]:
        require(
            folder in (0, 1) and encrypted in (0, 1) and state in ("ready", "verified")
        )
        require(type(size) is int and size >= 0)
        for stamp in (created, modified, deleted if deleted is not None else 0):
            require(
                type(stamp) in (float, int)
                and math.isfinite(stamp)
                and -11644473600 <= stamp < 253402300800
            )
        if i == "root":
            require(
                parent is None
                and name == ""
                and folder
                and deleted is None
                and ch is None
                and content is None
            )
            continue
        require(uuid(i) and uuid(content) and ch in channels and ch != "index")
        require(parent in nodes and nodes[parent][3] == 1)
        if parent == "root":
            require(ch == (i if folder else "root"))
        else:
            require(ch == nodes[parent][4] and encrypted == nodes[parent][8])
        if folder:
            require(size == 0 and digest is None and content == i)
        else:
            require(checksum(digest))
            signature = (ch, encrypted, size, digest)
            require(contents.setdefault(content, signature) == signature)
    for content, n, start, length, msg, digest, hashes in data["file_parts"]:
        require(
            content in contents
            and type(n) is int
            and n >= 0
            and type(start) is int
            and start >= 0
        )
        require(type(msg) is int and msg > 0 and checksum(digest))
        require(type(length) is int and 0 < length <= 3900000000)
        items = json.loads(hashes)
        require(
            type(items) is list
            and len(items) == (length + block - 1) // block
            and all(checksum(h) for h in items)
        )
