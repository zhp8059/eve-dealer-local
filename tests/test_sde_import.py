import tempfile
import unittest
import zipfile
from pathlib import Path
from app.sde import SDE
from app.store import Store


class ImportSafety(unittest.TestCase):
    def test_invalid_archives_preserve_previous_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.zip"
            store = Store(str(Path(tmp) / "test.db"))
            db = store.conn()
            try:
                db.execute("INSERT INTO categories VALUES (1, 'old', 'old', 1)")
                db.commit()
                sde = SDE(store, {})
                for bad in (None, "", "{"):
                    with self.subTest(bad=bad):
                        with zipfile.ZipFile(path, "w") as out:
                            if bad is not None:
                                for key in ("categories", "groups", "marketGroups", "types", "blueprints"):
                                    out.writestr(key + ".jsonl", bad)
                        sde.cancel()
                        with self.assertRaises(ValueError):
                            sde.import_local(path)
                        self.assertFalse(sde.busy())
                        self.assertEqual(db.execute("SELECT * FROM categories").fetchone()[1], "old")
            finally:
                db.close()
