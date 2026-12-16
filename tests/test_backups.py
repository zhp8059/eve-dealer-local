from pathlib import Path
import unittest,tempfile,sqlite3
from app.store import Store
from app.backups import folder,backup,startup,schedule

class Backups(unittest.TestCase):
    def test_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"test.db"
            db=Store(str(path))
            db.kv_set("sample",45)
            old=backup(path)
            db.kv_set("sample",99)
            db.close()
            startup(path,"1.21")
            startup(path,"1.21")
            self.assertEqual(len(list(folder(path).glob("*upgrade.db"))),1)
            schedule(path,old.name)
            startup(path,"1.21")
            db=Store(str(path))
            self.assertEqual(db.kv_get("sample"),45)
            db.close()
            self.assertEqual(len(list(folder(path).glob("*before-restore.db"))),1)
            self.assertFalse((folder(path)/"pending.txt").exists())
            (folder(path)/"bad.db").write_bytes(b"no sqlite")
            with self.assertRaises(sqlite3.DatabaseError):schedule(path,"bad.db")
            with self.assertRaises(ValueError):schedule(path,"../test.db")

