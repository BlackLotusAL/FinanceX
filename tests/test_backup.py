"""自动备份（每日启动去重、全局保留 10 份）与旧库迁移测试。"""
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from app import config
from app.storage import backup, db

_tmp = tempfile.mkdtemp()
_seq = [0]


def fresh():
    _seq[0] += 1
    config.DB_PATH = Path(_tmp) / f"bk_{_seq[0]}.db"
    config.BACKUP_DIR = Path(_tmp) / f"bk_dir_{_seq[0]}"
    conn = db.connect()
    db.init(conn)
    return conn


class TestBackupAndMigration(unittest.TestCase):
    def test_startup_dedup_and_global_keep_10(self):
        conn = fresh()
        conn.close()
        b1 = backup.create("startup")
        b2 = backup.create("startup")
        self.assertIsNotNone(b1)
        self.assertIsNone(b2)  # 同日不重复创建启动备份

        # 连续创建 12 次导入备份，加上启动备份共 13 次，最终全局应只保留 10 份
        for _ in range(12):
            time.sleep(0.01)
            self.assertIsNotNone(backup.create("import"))

        listed = backup.listing()
        self.assertEqual(len(listed), 10)
        self.assertTrue(all(x["kind"] in ("startup", "import") for x in listed))

    def test_legacy_db_migration(self):
        orig_default = config.DEFAULT_DB_PATH
        orig_legacy = config.LEGACY_DB_PATH
        orig_db = config.DB_PATH
        try:
            legacy_dir = Path(_tmp) / "legacy_case"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            legacy = legacy_dir / "wealthx.db"
            target = legacy_dir / "finance.db"
            config.DEFAULT_DB_PATH = target
            config.DB_PATH = target
            config.LEGACY_DB_PATH = legacy
            legacy.write_bytes(b"legacy-sqlite-placeholder")

            migrated = db.migrate_legacy_db()
            self.assertTrue(migrated)
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), b"legacy-sqlite-placeholder")
            # 再次调用不应覆盖已有目标库
            target.write_bytes(b"new-data")
            self.assertFalse(db.migrate_legacy_db())
            self.assertEqual(target.read_bytes(), b"new-data")
        finally:
            config.DEFAULT_DB_PATH = orig_default
            config.LEGACY_DB_PATH = orig_legacy
            config.DB_PATH = orig_db

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(_tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
