"""扁平分类、收支与储蓄率、年度利润表与 CSV 导出测试。"""
import tempfile
import unittest
from pathlib import Path

from app import config
from app.services import ledger, reports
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
        self.assertEqual(len(cats), 18)
        self.assertEqual({c["grp"] for c in cats}, {"salary", "invest", "deduct", "consume", "realized"})
        self.assertEqual(
            [c["name"] for c in cats if c["grp"] == "deduct"],
            ["养老保险", "医疗保险", "失业保险", "住房公积金", "个人所得税"],
        )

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
            ("2026-09-15", 4000, "expense", cid(conn, "养老保险"), "养老保险"),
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
        self.assertEqual(s["net_income"], 16000)
        self.assertEqual(s["deduct"], 4000)
        self.assertEqual(s["consume"], 3300)  # 3000 - 200 + 500
        self.assertEqual(s["expense"], 7300)
        self.assertEqual(s["balance"], 12700)
        self.assertAlmostEqual(s["rate"], 12700 / 16000)
        self.assertEqual(b["counts"]["uncategorized"], 1)
        self.assertEqual(b["totals"]["uncat_expense"], 500)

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

    def test_overview_data_and_default_year(self):
        conn = fresh()
        empty = reports.overview_data(conn)
        self.assertTrue(empty["empty"])
        self.assertEqual(len(empty["monthly"]), 12)
        self.assertEqual(len(empty["recent_12"]), 12)
        self.assertEqual(empty["consume_breakdown"], [])

        rows = [
            ("2026-08-15", 20000, "income", cid(conn, "基本工资"), "公司"),
            ("2026-08-15", 4000, "expense", cid(conn, "养老保险"), "养老保险"),
            ("2026-08-20", 1200, "expense", cid(conn, "餐饮食品"), "餐厅"),
            ("2026-08-22", 300, "expense", None, "待分类"),
            ("2026-09-05", 600, "expense", cid(conn, "住房通信"), "宽带"),
        ]
        for dt, amt, typ, cat, m in rows:
            conn.execute(
                "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
                (dt, amt, typ, cat, "manual", m),
            )
        conn.commit()

        # 未指定年份时自动取最新有流水年份（2026）
        ov = reports.overview_data(conn)
        self.assertFalse(ov["empty"])
        self.assertEqual(ov["year"], "2026")
        self.assertEqual(ov["latest_month"], "2026-09")
        self.assertEqual(ov["total"]["income"], 20000)
        self.assertEqual(ov["total"]["net_income"], 16000)
        self.assertEqual(ov["total"]["deduct"], 4000)
        self.assertEqual(ov["total"]["consume"], 2100)
        self.assertEqual(ov["total"]["balance"], 13900)
        self.assertAlmostEqual(ov["total"]["rate"], 13900 / 16000)

        m8 = ov["monthly"][7]
        self.assertTrue(m8["has_data"])
        self.assertEqual(m8["month"], "2026-08")
        self.assertEqual(m8["balance"], 14500)
        m9 = ov["monthly"][8]
        self.assertTrue(m9["has_data"])
        self.assertIsNone(m9["rate"])

        # 消费结构按金额降序排列，占比之和为 1
        bd = ov["consume_breakdown"]
        self.assertEqual([x["name"] for x in bd], ["餐饮食品", "住房通信", "未分类"])
        self.assertAlmostEqual(sum(x["share"] for x in bd), 1.0)
        self.assertEqual(ov["recent_12"][-1]["month"], "2026-09")
        self.assertEqual(len(ov["recent_12"]), 12)


if __name__ == "__main__":
    unittest.main()
