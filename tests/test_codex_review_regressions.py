"""核心业务回归测试（覆盖备份恢复、信用卡核销、资产负债表、利润表/桑基图、交易解析与工资单）。"""
import base64
import tempfile
import time
import unittest
from pathlib import Path

from app import config
from app.services import balance_sheet, importer, parsers, pdf_reader, reports, salary, trading_parsers
from app.storage import backup, db

_tmp = tempfile.mkdtemp()
_seq = [0]


def fresh():
    _seq[0] += 1
    config.DB_PATH = Path(_tmp) / f"reg_{_seq[0]}.db"
    config.BACKUP_DIR = Path(_tmp) / f"reg_bk_{_seq[0]}"
    conn = db.connect()
    db.init(conn)
    return conn


class TestCoreRegressions(unittest.TestCase):
    def test_restore_oldest_of_ten_backups_preserves_data(self):
        conn = fresh()
        conn.execute(
            "INSERT INTO flows(date,amount,type,source,merchant) VALUES ('2026-01-10', 123.45, 'expense', 'manual', '原始记录')"
        )
        conn.commit()
        conn.close()

        oldest = backup.create("manual")
        self.assertIsNotNone(oldest)

        conn = db.connect()
        conn.execute("DELETE FROM flows")
        conn.execute(
            "INSERT INTO flows(date,amount,type,source,merchant) VALUES ('2026-02-10', 999.00, 'expense', 'manual', '新记录')"
        )
        conn.commit()
        conn.close()

        for _ in range(config.BACKUP_KEEP - 1):
            time.sleep(0.01)
            backup.create("manual")

        self.assertEqual(len(backup.listing()), config.BACKUP_KEEP)

        backup.restore(oldest.name)
        conn = db.connect()
        rows = db.rows(conn.execute("SELECT merchant, amount FROM flows"))
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["merchant"], "原始记录")
        self.assertAlmostEqual(rows[0]["amount"], 123.45, places=2)

    def test_credit_card_unique_order_no_and_reconciliation_guards(self):
        conn = fresh()
        pg = pdf_reader.PdfPage(1, [
            pdf_reader.Span(10, 740, "农业银行信用卡电子对账单"),
            pdf_reader.Span(10, 700, "消费"),
            pdf_reader.Span(10, 680, "260910 260911 1234 支付宝-咖啡馆A -100.00/CNY -100.00/CNY"),
            pdf_reader.Span(10, 660, "260910 260911 1234 支付宝-咖啡馆B -100.00/CNY -100.00/CNY"),
            pdf_reader.Span(10, 640, "260910 260911 1234 支付宝-书店 -80.00/CNY -80.00/CNY"),
            pdf_reader.Span(10, 620, "260910 260911 1234 支付宝-餐厅 -60.00/CNY -60.00/CNY"),
        ])
        cc_rows = parsers.parse_credit_card_abc([pg])
        self.assertEqual(len(cc_rows), 4)
        self.assertNotEqual(cc_rows[0]["order_no"], cc_rows[1]["order_no"])

        alipay_csv = (
            "交易时间,交易对方,商品说明,收/支,金额,交易状态,交易订单号,收/付款方式\n"
            "2026-09-10 10:00:00,咖啡馆,拿铁,支出,100.00,交易成功,AP_1,农业银行信用卡(1234)\n"
            "2026-09-10 10:00:00,公司报销,报销,收入,100.00,交易成功,AP_INC,余额宝\n"
            "2026-09-10 11:00:00,书店,买书,支出,80.00,交易成功,AP_OTH,招商银行信用卡(9999)\n"
            "2026-09-10 12:00:00,餐厅,午餐,支出,60.00,交易成功,AP_UNK,\n"
        ).encode("utf-8-sig")
        ap_rows = parsers.parse_alipay(alipay_csv)
        # 模拟重复上传第一条支付宝记录，验证去重后最多核销 1 笔信用卡消费
        dup_ap = dict(ap_rows[0])
        all_rows = []
        for idx, r in enumerate(ap_rows + [dup_ap] + cc_rows):
            r["id"] = idx
            r["state"] = "duplicate" if idx == len(ap_rows) else "ok"
            r["checked"] = idx != len(ap_rows)
            r["verify_status"] = ""
            r["matched_info"] = None
            all_rows.append(r)

        recon, _ = importer._cross_verify_credit_card(conn, all_rows)
        # 仅 100(农行1234) 与 60(空支付方式兜底) 核销；另一笔 100 与他行 80 均保留为 ok
        self.assertEqual(recon["matched_count"], 2)
        cc_out = [r for r in all_rows if r["source"] == "credit_card"]
        self.assertEqual(sum(1 for r in cc_out if r["state"] == "verified_dup"), 2)
        self.assertEqual(sum(1 for r in cc_out if r["state"] == "ok" and r["checked"]), 2)
        conn.close()

    def test_inactive_asset_retained_and_holdings_trend_respects_max_month(self):
        conn = fresh()
        balance_sheet.save_snapshot(conn, "2026-01", [
            {"name": "定期存款A", "bucket": "cash", "currency": "CNY", "amount": 1000.0},
            {"name": "银行卡活期", "bucket": "cash", "currency": "CNY", "amount": 500.0},
        ])
        keep = [it for it in balance_sheet.get_snapshot(conn, "2026-01")["items"] if it["name"] == "银行卡活期"]
        balance_sheet.save_snapshot(conn, "2026-02", [
            {"id": keep[0]["id"], "name": "银行卡活期", "bucket": "cash", "currency": "CNY", "amount": 600.0},
        ])
        conn.executemany(
            "INSERT INTO trading_holdings(account_id,as_of,asset_class,symbol,name,quantity,currency,market_value) "
            "VALUES (?,?,?,?,?,?,?,?)",
            [
                ("alipay_fund", "2026-01-31", "fund", "000001", "基金A", 500, "CNY", 500.0),
                ("alipay_fund", "2026-02-28", "fund", "000001", "基金A", 700, "CNY", 700.0),
            ],
        )
        conn.commit()

        ov = balance_sheet.overview(conn, "2026")
        by_m = {p["month"]: p["net_worth"] for p in ov["trend"]}
        self.assertAlmostEqual(by_m["2026-01"], 2000.0, places=2)
        self.assertAlmostEqual(by_m["2026-02"], 1300.0, places=2)
        self.assertEqual(ov["as_of_month"], "2026-02")
        conn.close()

    def test_income_statement_includes_trading_yield_funding_and_trading_only_months(self):
        conn = fresh()
        sal = conn.execute("SELECT id FROM categories WHERE name='基本工资'").fetchone()[0]
        conn.execute(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES ('2026-06-15', 10000, 'income', ?, 'manual', '公司')",
            (sal,),
        )
        conn.execute(
            "INSERT INTO trading_monthly(account_id,month,currency,realized_pnl,yield_income,funding_fee) "
            "VALUES ('binance','2026-08','USD', 0.0, 10.0, -2.0)"
        )
        conn.commit()
        rep = reports.income_statement(conn, "2026")
        self.assertEqual(rep["months"], [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertAlmostEqual(rep["realized"]["trading"][7], 57.60, places=2)
        self.assertAlmostEqual(rep["total"]["comprehensive_net"], 10057.60, places=2)
        conn.close()

    def test_sankey_handles_net_refunds_negative_income_and_transfers(self):
        conn = fresh()
        sal = conn.execute("SELECT id FROM categories WHERE name='基本工资'").fetchone()[0]
        div = conn.execute("SELECT id FROM categories WHERE name='利息与分红'").fetchone()[0]
        food = conn.execute("SELECT id FROM categories WHERE name='餐饮食品'").fetchone()[0]
        shop = conn.execute("SELECT id FROM categories WHERE name='日用购物'").fetchone()[0]
        conn.executemany(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
            [
                ("2026-05-15", 1000.0, "income", sal, "manual", "公司"),
                ("2026-05-16", -100.0, "income", div, "manual", "利息冲回"),
                ("2026-05-16", -100.0, "expense", food, "alipay", "餐饮退款"),
                ("2026-05-17", 200.0, "expense", shop, "alipay", "超市"),
                ("2026-05-18", 500.0, "transfer", None, "manual", "内部转账"),
            ],
        )
        conn.commit()
        sk = reports.sankey_data(conn, month="2026-05")
        self.assertAlmostEqual(sk["summary"]["income"], 900.0, places=2)
        self.assertAlmostEqual(sk["summary"]["expense"], 100.0, places=2)
        self.assertAlmostEqual(sk["summary"]["cash_retained"], 800.0, places=2)
        by_col = {c: round(sum(n["value"] for n in sk["nodes"] if n["col"] == c), 2) for c in range(4)}
        self.assertEqual(by_col[0], by_col[1])
        self.assertEqual(by_col[1], by_col[2])
        self.assertEqual(by_col[2], by_col[3])
        conn.close()

    def test_ant_fund_dividend_reinvestment_and_fully_redeemed_exclusion(self):
        cover = pdf_reader.PdfPage(1, [pdf_reader.Span(40, 700, "蚂蚁（杭州）基金 基金交易明细")])
        pg = pdf_reader.PdfPage(2, [
            pdf_reader.Span(95, 700, "2026/05/01"),
            pdf_reader.Span(160, 700, "用户买入"),
            pdf_reader.Span(210, 700, "测试指数基金A"),
            pdf_reader.Span(300, 700, "000001"),
            pdf_reader.Span(360, 700, "1000.00"),
            pdf_reader.Span(410, 700, "1000.00"),
            pdf_reader.Span(460, 700, "1000.00"),
            pdf_reader.Span(510, 700, "0.00"),
            pdf_reader.Span(95, 640, "2026/05/20"),
            pdf_reader.Span(160, 640, "红利再投资"),
            pdf_reader.Span(210, 640, "测试指数基金A"),
            pdf_reader.Span(300, 640, "000001"),
            pdf_reader.Span(410, 640, "12.50"),
            pdf_reader.Span(460, 640, "10.00"),
            pdf_reader.Span(510, 640, "0.00"),
            pdf_reader.Span(95, 580, "2026/05/01"),
            pdf_reader.Span(160, 580, "用户买入"),
            pdf_reader.Span(210, 580, "亏损基金B"),
            pdf_reader.Span(300, 580, "000002"),
            pdf_reader.Span(360, 580, "1000.00"),
            pdf_reader.Span(410, 580, "1000.00"),
            pdf_reader.Span(460, 580, "1000.00"),
            pdf_reader.Span(510, 580, "0.00"),
            pdf_reader.Span(95, 520, "2026/05/20"),
            pdf_reader.Span(160, 520, "用户卖出"),
            pdf_reader.Span(210, 520, "亏损基金B"),
            pdf_reader.Span(300, 520, "000002"),
            pdf_reader.Span(340, 520, "0.00"),
            pdf_reader.Span(380, 520, "1000.00"),
            pdf_reader.Span(420, 520, "800.00"),
            pdf_reader.Span(460, 520, "1000.00"),
            pdf_reader.Span(510, 520, "0.00"),
        ])
        res = trading_parsers.parse_alipay_fund_pdf([cover, pg])
        ms = res["monthly"]["2026-05"]
        self.assertAlmostEqual(ms["yield_income"], 12.50, places=2)
        self.assertEqual(len(res["holdings"]), 1)
        self.assertEqual(res["holdings"][0]["symbol"], "000001")
        self.assertAlmostEqual(res["holdings"][0]["quantity"], 1010.0, places=2)

    def test_binance_options_wallet_and_futures_ledger_precedence(self):
        conn = fresh()
        p1 = pdf_reader.PdfPage(1, [
            pdf_reader.Span(10, 740, "ACCOUNT STATEMENT Binance"),
            pdf_reader.Span(10, 720, "Jun 1, 2026 - Jun 30, 2026"),
            pdf_reader.Span(10, 680, "Opening Total Account Value: 0.00 USD"),
            pdf_reader.Span(10, 660, "Total Account Value (Net of Debt): 1,000.00 USD"),
        ])
        p2 = pdf_reader.PdfPage(2, [
            pdf_reader.Span(10, 720, "Funding Spot & Margin Futures Options Earn Stock Alpha"),
            pdf_reader.Span(10, 700, "0.00 USD 0.00 USD 0.00 USD 1,000.00 USD 0.00 USD 0.00 USD 0.00 USD"),
        ])
        stmt = trading_parsers.parse_binance_stmt_pdf([p1, p2])
        self.assertAlmostEqual(stmt["monthly"]["2026-06"]["invest_value"], 1000.0, places=2)

        fut_csv = (
            "时间,代币名称/币种名称/币对,方向,价格,数量,金额,已实现利润,手续费\n"
            "2026-06-15 10:00:00,BTCUSDT,SELL,65000,0.1,6500,100.0,3.25\n"
        )
        led_csv = (
            "用户 ID,时间,账户,操作,币种,变更,备注\n"
            "1,2026-06-15 10:00:00,UM,Realized Profit and Loss,USDT,100.0,\n"
            "1,2026-06-15 10:00:00,UM,Fee,USDT,-3.25,\n"
        )
        # 仅合约 CSV 保留盈亏与手续费；同批合并流水时以流水为准不翻倍
        solo = trading_parsers.merge_trading_batch([trading_parsers.parse_binance_futures(fut_csv)])
        self.assertAlmostEqual(solo["monthly"][0]["realized_pnl"], 100.0, places=2)
        self.assertAlmostEqual(solo["monthly"][0]["fees"], 3.25, places=2)

        both = trading_parsers.merge_trading_batch([
            stmt,
            trading_parsers.parse_binance_futures(fut_csv),
            trading_parsers.parse_binance_ledger(led_csv),
        ])
        importer.confirm(conn, {"rows": [], "trading": both})
        row = db.one(conn.execute("SELECT realized_pnl, fees, ending_equity FROM trading_monthly WHERE account_id='binance' AND month='2026-06'"))
        self.assertAlmostEqual(row["realized_pnl"], 100.0, places=2)
        self.assertAlmostEqual(row["fees"], 3.25, places=2)
        self.assertAlmostEqual(row["ending_equity"], 1000.0, places=2)
        ov = balance_sheet.overview(conn, "2026")
        self.assertAlmostEqual(ov["summary"]["net_worth"], 7200.0, places=2)
        conn.close()

    def test_trading_batch_dedup_snapshot_as_of_order_and_dated_holdings(self):
        conn = fresh()
        # 1. 同一交易文件重复上传不翻倍
        ledger_bytes = (
            "用户 ID,时间,账户,操作,币种,变更,备注\n"
            "1,2026-06-05 10:00:00,Spot,Deposit,USDT,1000,\n"
        ).encode("utf-8-sig")
        b64 = base64.b64encode(ledger_bytes).decode("ascii")
        pv = importer.preview(conn, [{"name": "a.csv", "data": b64}, {"name": "b.csv", "data": b64}])
        self.assertAlmostEqual(pv["trading"]["monthly"][0]["deposit"], 1000.0, places=2)

        # 2. 同月多份快照按 as_of 取最新，与上传顺序无关
        jan31 = {
            "kind": "binance_stmt", "account_id": "binance", "currency": "USD", "as_of": "2026-01-31",
            "monthly": {"2026-01": {**trading_parsers._empty_month("binance", "2026-01", "USD"), "ending_equity": 2000.0}},
            "holdings": [],
        }
        jan15 = {
            "kind": "binance_stmt", "account_id": "binance", "currency": "USD", "as_of": "2026-01-15",
            "monthly": {"2026-01": {**trading_parsers._empty_month("binance", "2026-01", "USD"), "ending_equity": 1000.0}},
            "holdings": [],
        }
        self.assertAlmostEqual(trading_parsers.merge_trading_batch([jan31, jan15])["monthly"][0]["ending_equity"], 2000.0, places=2)
        self.assertAlmostEqual(trading_parsers.merge_trading_batch([jan15, jan31])["monthly"][0]["ending_equity"], 2000.0, places=2)

        # 3. 批量合并保留每个历史日期的持仓快照
        h1 = {
            "kind": "alipay_fund", "account_id": "alipay_fund", "currency": "CNY", "as_of": "2026-01-31",
            "monthly": {},
            "holdings": [{"account_id": "alipay_fund", "as_of": "2026-01-31", "asset_class": "fund", "symbol": "000001", "name": "基金A", "quantity": 1000.0, "currency": "CNY", "price": None, "cost_price": None, "market_value": 1000.0, "unrealized_pnl": None, "extra": {}}],
        }
        h2 = {
            "kind": "alipay_fund", "account_id": "alipay_fund", "currency": "CNY", "as_of": "2026-02-28",
            "monthly": {},
            "holdings": [{"account_id": "alipay_fund", "as_of": "2026-02-28", "asset_class": "fund", "symbol": "000001", "name": "基金A", "quantity": 1200.0, "currency": "CNY", "price": None, "cost_price": None, "market_value": 1300.0, "unrealized_pnl": None, "extra": {}}],
        }
        importer.confirm(conn, {"rows": [], "trading": trading_parsers.merge_trading_batch([h1, h2])})
        self.assertAlmostEqual(balance_sheet._latest_trading_as_of(conn, max_month="2026-01")["alipay_fund"]["snapshot"]["ending_equity"], 1000.0, places=2)
        self.assertAlmostEqual(balance_sheet._latest_trading_as_of(conn, max_month="2026-02")["alipay_fund"]["snapshot"]["ending_equity"], 1300.0, places=2)
        conn.close()

    def test_scientific_notation_quoted_csv_and_okx_usd_liquidation(self):
        self.assertAlmostEqual(trading_parsers._fnum("1e-5"), 1e-5, places=9)
        self.assertAlmostEqual(trading_parsers._fnum("-2.5E+3"), -2500.0, places=2)

        quoted_spot = (
            '"订单编号","时间","交易对","方向","价格","已执行","金额","手续费"\n'
            '"S1","2026-06-12 09:00:00","BTCUSDT","BUY","60000","0.01","600","0.6"\n'
        ).encode("utf-8-sig")
        parsed = trading_parsers.sniff_and_parse("spot.csv", quoted_spot)
        self.assertEqual(parsed["kind"], "binance_spot")
        self.assertAlmostEqual(parsed["trading"]["monthly"]["2026-06"]["trade_volume"], 600.0, places=2)

        okx_csv = (
            "时间,账单类型,交易品种,交易类型,仓位余额变动,交易账户余额变动-USD,收益-USD,手续费-USD,交易账户余额单位,交易账户余额,交易账户余额-USD\n"
            "2026-06-10 12:00:00,永续合约,BTC-USD-SWAP,强平惩罚费,-0.001,-60.0,0,0,BTC,0.1,6000\n"
            "2026-06-11 12:00:00,永续合约,BTC-USD-SWAP,穿仓代偿,0.0005,30.0,0,0,BTC,0.1,6000\n"
        )
        ms = trading_parsers.parse_okx_unified(okx_csv)["monthly"]["2026-06"]
        self.assertAlmostEqual(ms["fees"], 60.0, places=2)
        self.assertAlmostEqual(ms["realized_pnl"], 30.0, places=2)

    def test_salary_preserves_category_id_and_signed_adjustments(self):
        conn = fresh()
        base_cid = conn.execute("SELECT id FROM categories WHERE name='基本工资'").fetchone()[0]
        tax_cid = conn.execute("SELECT id FROM categories WHERE name='个人所得税'").fetchone()[0]
        conn.executemany(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant,description,tag) VALUES (?,?,?,?,?,?,?,?)",
            [
                ("2026-06-15", 20000.0, "income", base_cid, "manual", "工资单", "六月工资", "工资单"),
                ("2026-06-15", -100.0, "expense", tax_cid, "manual", "工资单", "个税退税", "工资单"),
            ],
        )
        conn.commit()
        sheet = salary.get_sheet(conn, "2026-06")
        res = salary.save_sheet(conn, "2026-06", "2026-06-15", sheet["income_items"], sheet["deduct_items"])
        self.assertAlmostEqual(res["gross_income"], 20000.0, places=2)
        self.assertAlmostEqual(res["total_deduct"], -100.0, places=2)
        self.assertAlmostEqual(res["net_pay"], 20100.0, places=2)
        saved_inc = db.one(conn.execute("SELECT category_id FROM flows WHERE substr(date,1,7)='2026-06' AND type='income'"))
        self.assertEqual(saved_inc["category_id"], base_cid)
        conn.close()


if __name__ == "__main__":
    unittest.main()
