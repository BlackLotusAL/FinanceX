"""账户移除/隐藏、单币种人民币快照总览与统一自动备份策略测试。"""
import tempfile
import time
import unittest
from pathlib import Path

from app import config
from app.services import stocktake
from app.storage import backup, db

_tmp = tempfile.mkdtemp()
_seq = [0]


def fresh():
    _seq[0] += 1
    config.DB_PATH = Path(_tmp) / f"st_{_seq[0]}.db"
    config.BACKUP_DIR = Path(_tmp) / f"st_bk_{_seq[0]}"
    conn = db.connect()
    db.init(conn)
    return conn


class TestStocktakeAndBackup(unittest.TestCase):
    def test_account_remove_deletes_unused_and_hides_used(self):
        conn = fresh()
        a1 = stocktake.create_account(conn, "未使用卡")["id"]
        a2 = stocktake.create_account(conn, "交易账户", "全部券商汇总")["id"]
        stocktake.save_stocktake(conn, "2026-08", "2026-09-01", [{"account_id": a2, "balance": 120000}])

        r1 = stocktake.remove_account(conn, a1)
        r2 = stocktake.remove_account(conn, a2)
        self.assertEqual(r1["mode"], "deleted")
        self.assertEqual(r2["mode"], "hidden")
        self.assertEqual(len(stocktake.visible_accounts(conn)), 0)
        # 历史快照完整保留已隐藏账户
        det = stocktake.snapshot_detail(conn, "2026-08")
        self.assertEqual(det["net"], 120000)
        self.assertEqual(det["items"][0]["name"], "交易账户")
        # 新盘点月不再出现已隐藏账户
        st9 = stocktake.stocktake_form(conn, "2026-09")
        self.assertEqual(len(st9["accounts"]), 0)

    def test_overview_series_gap_and_month_switch(self):
        conn = fresh()
        bank = stocktake.create_account(conn, "招商银行")["id"]
        trade = stocktake.create_account(conn, "交易账户")["id"]
        debt = stocktake.create_account(conn, "借款")["id"]

        stocktake.save_stocktake(conn, "2025-12", "2026-01-02", [
            {"account_id": bank, "balance": 50000}, {"account_id": trade, "balance": 50000},
        ])
        # 2026-01 刻意未盘点
        stocktake.save_stocktake(conn, "2026-02", "2026-03-02", [
            {"account_id": bank, "balance": 60000},
            {"account_id": trade, "balance": 80000},
            {"account_id": debt, "balance": -10000},
        ])
        ov = stocktake.overview(conn)
        self.assertEqual(ov["month"], "2026-02")
        self.assertEqual(ov["detail"]["net"], 130000)
        self.assertEqual(ov["base"]["month"], "2025-12")
        self.assertIsNone(ov["prev"])  # 2026-01 未盘点
        self.assertEqual([s["net"] for s in ov["series"]], [100000, None, 130000])

        # 切换到历史月 2025-12
        ov_old = stocktake.overview(conn, "2025-12")
        self.assertEqual(ov_old["month"], "2025-12")
        self.assertEqual(ov_old["detail"]["net"], 100000)

    def test_unified_backup_startup_once_per_day_and_global_keep_10(self):
        conn = fresh()
        conn.close()
        b1 = backup.create("startup")
        b2 = backup.create("startup")
        self.assertIsNotNone(b1)
        self.assertIsNone(b2)  # 同日第二次启动不重复备份

        for i in range(12):
            time.sleep(0.005)
            backup.create("import" if i % 2 == 0 else "stocktake")
        items = backup.listing()
        self.assertEqual(len(items), config.BACKUP_KEEP)

    def test_migrate_legacy_db(self):
        base = Path(_tmp) / "legacy_mig"
        base.mkdir(parents=True, exist_ok=True)
        legacy = base / "wealthx.db"
        target = base / "finance.db"
        if legacy.exists():
            legacy.unlink()
        if target.exists():
            target.unlink()
        legacy.write_bytes(b"sqlite-legacy-data")

        orig_def, orig_leg, orig_db = config.DEFAULT_DB_PATH, config.LEGACY_DB_PATH, config.DB_PATH
        try:
            config.DEFAULT_DB_PATH = target
            config.LEGACY_DB_PATH = legacy
            config.DB_PATH = target
            self.assertTrue(db.migrate_legacy_db())
            self.assertTrue(target.exists())
            self.assertFalse(legacy.exists())
            self.assertEqual(target.read_bytes(), b"sqlite-legacy-data")

            # 目标已存在时不再覆盖
            legacy.write_bytes(b"newer-legacy-should-not-overwrite")
            self.assertFalse(db.migrate_legacy_db())
            self.assertEqual(target.read_bytes(), b"sqlite-legacy-data")
        finally:
            config.DEFAULT_DB_PATH, config.LEGACY_DB_PATH, config.DB_PATH = orig_def, orig_leg, orig_db


if __name__ == "__main__":
    unittest.main()
