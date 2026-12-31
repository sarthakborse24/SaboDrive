import json
import logging
import re
import sqlite3
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

import win32crypt


def uid():
    return uuid4().hex


def validate(name):
    if (
        not name
        or name.endswith((" ", "."))
        or len(name.encode("utf-16-le")) > 510
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        or re.fullmatch(
            r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]",
            name.split(".")[0].rstrip(),
            re.IGNORECASE,
        )
    ):
        raise ValueError("Invalid Windows name")
    return name


def protect(data):
    return win32crypt.CryptProtectData(
        json.dumps(data).encode(), "SaboDrive", None, None, None, 1
    )


def unprotect(blob):
    return json.loads(win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1])


def save_secret(path, data):
    raw = protect(data)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)


def load_secret(path):
    return json.loads(
        win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
    )


def configure(home):
    home.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("drive")
    log.addHandler(
        RotatingFileHandler(home / "events.log", maxBytes=500000, backupCount=3)
    )
    log.propagate = False
    return log


def database(home):
    for d in ["cache", "staging", "offline", "temp", "thumbnails"]:
        (home / d).mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(home / "index.sqlite")
    db.row_factory = sqlite3.Row
    db.create_function("fold", 1, str.casefold, deterministic=True)
    db.executescript("""
    pragma foreign_keys=on;
    pragma journal_mode=WAL;
    pragma synchronous=FULL;
    """)
    version = db.execute("pragma user_version").fetchone()[0]
    if version > 5:
        raise ValueError("Newer database format")
    if not version:
        db.executescript("""
        begin;
        create table settings(k text primary key,v text);
        create table accounts(id integer primary key,name text,premium integer);
        create table channels(id text primary key,title text,peer integer,token integer,marker text unique);
        create table nodes(id text primary key,parent text references nodes, name text,dir integer,channel text references channels,created real,modified real,deleted real, encrypted integer, state text,size integer,hash text,content text);
        create unique index names on nodes(parent,fold(name)) where deleted is null;
        create index duplicates on nodes(hash,size,channel,encrypted,state);
        create view folders as select * from nodes where dir=1;
        create view files as select * from nodes where dir=0;
        create table file_parts(content text,n integer,start integer,length integer,msg integer,hash text,blocks text,primary key(content,n));
        create table transfer_queue(id text primary key references nodes, status text,progress integer,priority integer,error text,limit_bytes integer);
        create table cache_blocks(k text primary key,size integer,used real,pinned integer);
        insert into nodes values('root',null,'',1,null,unixepoch(),unixepoch(),null,0,'ready',0,null,null);
        pragma user_version=1;
        commit;
        """)
    if version < 2:
        db.executescript("""
        begin;
        create index parts_range on file_parts(content,start);
        create index eviction on cache_blocks(pinned,used);
        create table journal(id text primary key references nodes,kind text,expected integer,started real);
        create table revisions(id integer primary key check(id=1),current integer,saved integer);
        insert into revisions values(1,0,0);
        create trigger new_folder after insert on nodes when new.dir=1 begin
            update revisions set current=current+1;
        end;
        create trigger changed after update of name,parent,deleted,state on nodes
        when new.state in ('ready','verified') and old.state!='verified' begin
            update revisions set current=current+1;
        end;
        pragma user_version=2;
        commit;
        """)
    if version < 3:
        db.executescript("""
        begin;
        create table edits(id text primary key references nodes,previous text unique references nodes,generation text unique);
        pragma user_version=3;
        commit;
        """)
    if version < 4:
        db.executescript("""
        begin;
        create table moves(destination text primary key references nodes,source text references nodes,content text,parent text,name text);
        pragma user_version=4;
        commit;
        """)
    if version < 5:
        db.executescript("""
        begin;
        create table inbox(channel text references channels,msg integer,name text,size integer,modified real,imported text references nodes,primary key(channel,msg));
        create table cursors(channel text primary key references channels,last_msg integer);
        pragma user_version=5;
        commit;
        """)
    return db


class Mock:
    def __init__(self, path):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)

    async def create(self, title, marker):
        peer = int(uid()[:14], 16)
        (self.path / str(peer)).mkdir()
        return peer, 0

    async def rename(self, ch, title):
        pass

    async def put(self, ch, path, name):
        import asyncio
        import shutil

        msg = int(uid()[:14], 16)
        await asyncio.to_thread(
            shutil.copyfile, path, self.path / str(ch["peer"]) / str(msg)
        )
        return msg

    async def read(self, ch, msg, start, count):
        with (self.path / str(ch["peer"]) / str(msg)).open("rb") as f:
            f.seek(start)
            return f.read(count)
