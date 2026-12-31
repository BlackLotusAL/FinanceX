"""扁平分类、收支与储蓄率、固定收支模板、年度利润表与 CSV 导出测试。"""
import tempfile
import unittest
from pathlib import Path

from app import config
from app.services import ledger, reports, templates
from app.storage import db

_tmp = tempfile.mkdtemp()
_seq = [0]


def fresh():
    _seq[0] += 1
    config.DB_PATH = Path(_tmp) / f"led_{_seq[0]}.db"
    config.BACKUP_DIR = Path(_tmp) / f"led_bk_{_seq[0]}"
    conn = db.connect()
    db.init(conn)
    return conn


def cid(conn, name):
    return conn.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()[0]


class TestLedgerAndReports(unittest.TestCase):
    def test_default_flat_categories(self):
        conn = fresh()
        cats = ledger.categories(conn)
        self.assertEqual(len(cats), 15)
        self.assertEqual({c["grp"] for c in cats}, {"salary", "invest", "deduct", "consume"})

    def test_summarize_savings_rate_and_uncategorized(self):
        conn = fresh()
        # 无工资收入时，储蓄率应为 None
        conn.execute(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
            ("2026-08-10", 50.0, "income", cid(conn, "利息与分红"), "manual", "余额宝"),
        )
        conn.commit()
        self.assertIsNone(ledger.summarize(ledger.month_flows(conn, "2026-08"))["rate"])

        # 有工资收入 + 工资减扣 + 消费 + 退款 + 未分类支出
        rows = [
            ("2026-09-15", 20000, "income", cid(conn, "基本工资"), "工资"),
            ("2026-09-15", 4000, "expense", cid(conn, "社保"), "社保"),
            ("2026-09-16", 3000, "expense", cid(conn, "餐饮食品"), "三餐"),
            ("2026-09-18", -200, "expense", cid(conn, "餐饮食品"), "退款"),
            ("2026-09-20", 500, "expense", None, "待补分类店"),
        ]
        for dt, amt, typ, cat, m in rows:
            conn.execute(
                "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
                (dt, amt, typ, cat, "manual", m),
            )
        conn.commit()
        b = ledger.bills_data(conn, "2026-09")
        s = b["summary"]
        self.assertEqual(s["income"], 20000)
        self.assertEqual(s["deduct"], 4000)
        self.assertEqual(s["consume"], 3300)  # 3000 - 200 + 500
        self.assertEqual(s["expense"], 7300)
        self.assertEqual(s["balance"], 12700)
        self.assertAlmostEqual(s["rate"], 12700 / 20000)
        self.assertEqual(b["counts"]["uncategorized"], 1)
        self.assertEqual(b["totals"]["uncat_expense"], 500)

    def test_templates_clamp_and_apply(self):
        conn = fresh()
        t1 = templates.create(conn, {
            "day": 31, "type": "expense", "category_id": cid(conn, "住房通信"),
            "merchant": "房东", "description": "房租", "amount": 4200,
        })["id"]
        t2 = templates.create(conn, {
            "day": 15, "type": "income", "category_id": cid(conn, "基本工资"),
            "merchant": "公司", "description": "月薪", "amount": 20000,
        })["id"]
        listed = templates.list_for_month(conn, "2026-02")
        by = {x["id"]: x for x in listed}
        self.assertEqual(by[t1]["target_date"], "2026-02-28")
        self.assertTrue(by[t1]["clamped"])
        self.assertFalse(by[t1]["exists"])

        res = templates.apply(conn, "2026-02", [{"id": t1}, {"id": t2, "amount": 21500}])
        self.assertEqual(res["count"], 2)
        listed2 = templates.list_for_month(conn, "2026-02")
        self.assertTrue(all(x["exists"] for x in listed2))
        flows = ledger.month_flows(conn, "2026-02")
        self.assertEqual({f["amount"] for f in flows}, {4200, 21500})
        self.assertTrue(all(f["tag"] == "固定收支" and f["source"] == "template" for f in flows))

    def test_income_statement_and_csv_export(self):
        conn = fresh()
        conn.execute(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
            ("2026-03-15", 10000, "income", cid(conn, "基本工资"), "manual", "公司"),
        )
        conn.execute(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
            ("2026-03-20", 120, "expense", None, "manual", "未分类商户"),
        )
        conn.commit()
        rep = reports.income_statement(conn, "2026")
        self.assertEqual(rep["months"], [1, 2, 3])
        self.assertEqual(rep["uncat"]["expense"][2], 120)
        self.assertEqual(rep["total"]["balance"], 9880)

        csv_text = reports.export_csv(conn).decode("utf-8-sig")
        self.assertIn("性质组,分类,金额", csv_text)
        self.assertIn("未分类商户", csv_text)


if __name__ == "__main__":
    unittest.main()
