"""Local SQLite backups. Restore only on an explicit request at next startup."""
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path


def folder(db):
    return Path(db).resolve().parent/"backups"


def verify(conn):
    if conn.execute("PRAGMA quick_check").fetchone()[0]!="ok":
        raise ValueError("数据库完整性检查失败")
    for query in ("SELECT k,v FROM kv","SELECT type_id FROM types",
                  "SELECT character_id FROM characters","SELECT scope,item_id FROM blueprints"):
        conn.execute(query+" LIMIT 0")


def backup(db,reason="manual"):
    source=Path(db).resolve()
    directory=folder(db)
    directory.mkdir(parents=True,exist_ok=True)
    name=datetime.now().strftime("%Y%m%d-%H%M%S-%f")+"-"+reason+".db"
    target=directory/name
    tmp=target.with_suffix(".partial")
    try:
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst,pages=512)
            dst.execute("PRAGMA journal_mode=DELETE")
            verify(dst)
        os.replace(tmp,target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def checked(db,name):
    src=(folder(db)/name).resolve()
    if src.parent!=folder(db) or src.name!=name or src.suffix!=".db" or not src.is_file():
        raise ValueError("请选择备份目录内已有的 .db 文件")
    return src


def schedule(db,name):
    src=checked(db,name)
    with closing(sqlite3.connect(src.as_uri()+"?mode=ro",uri=True)) as conn:
        verify(conn)
    (folder(db)/"pending.txt").write_text(name,encoding="utf8")


def startup(db,version):
    root=folder(db)
    marker=root/"pending.txt"
    stamp=root/"last-version.txt"
    if marker.is_file():
        name=marker.read_text(encoding="utf8")
        src=checked(db,name)
        with closing(sqlite3.connect(src.as_uri()+"?mode=ro",uri=True)) as origin:
            verify(origin)
            if Path(db).exists():
                backup(db,"before-restore")
            with closing(sqlite3.connect(db)) as dest:
                origin.backup(dest)
                verify(dest)
        marker.unlink()
    elif Path(db).is_file() and (not stamp.is_file() or stamp.read_text(encoding="utf8")!=version):
        backup(db,"upgrade")
    root.mkdir(exist_ok=True)
    stamp.write_text(version,encoding="utf8")

