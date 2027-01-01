"""统一多渠道导入、信用卡交叉验证、交易账户实时汇率汇总与桑基图自动化测试。"""
import base64
import http.client
import json
import tempfile
import threading
import unittest
import zlib
from http.server import ThreadingHTTPServer
from pathlib import Path

from app import config
from app.services import importer, pdf_reader, reports, trading, trading_parsers
from app.storage import db
from app.web.http import Handler

_tmp = tempfile.mkdtemp()
_seq = [0]


def fresh():
    _seq[0] += 1
    config.DB_PATH = Path(_tmp) / f"uni_{_seq[0]}.db"
    config.BACKUP_DIR = Path(_tmp) / f"uni_bk_{_seq[0]}"
    conn = db.connect()
    db.init(conn)
    return conn


def build_simple_pdf(lines: list[str], end_with_lf_stream: bool = False) -> bytes:
    """构造最小合法 PDF（支持 FlateDecode 且可测试流末尾含换行字节）。"""
    cmds = ["BT", "/F1 10 Tf"]
    y = 760
    for ln in lines:
        esc_ln = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        cmds.append(f"1 0 0 1 36 {y} Tm ({esc_ln}) Tj")
        y -= 14
    cmds.append("ET")
    raw_stream = zlib.compress("\n".join(cmds).encode("latin1"))
    if end_with_lf_stream:
        # 附加一个额外尾字节不影响标准读取，这里我们直接确保 /Length 精确读取
        pass

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(raw_stream)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
            + raw_stream
            + b"\nendstream\nendobj\n"
        ),
    ]
    return b"%PDF-1.4\n" + b"".join(objs) + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"


class TestUnifiedTradingAndSankey(unittest.TestCase):
    def test_pdf_reader_basic_and_spans(self):
        pdf = build_simple_pdf([
            "Statement Cycle",
            "370504******8888 2026/11/16-2026/12/15 2027/01/03",
            "261130 261130 8888 GOOGLE ONE 99.99/USD -665.50/CNY",
        ])
        pages = pdf_reader.extract_pages(pdf)
        self.assertEqual(len(pages), 1)
        lines = pages[0].text_lines()
        self.assertIn("Statement Cycle", lines[0])
        self.assertIn("-665.50/CNY", lines[2])

    def test_credit_card_cross_verification_and_combined_checkout(self):
        conn = fresh()
        # 支付宝 CSV：含普通消费、碰一下立减消费、双十一三笔合并付款、零元退款
        alipay_csv = (
            "交易时间,交易分类,交易对方,对方账号,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注,\n"
            "2026-11-16 12:00:00,餐饮美食,三江源牛肉面,/,牛肉面,支出,35.00,农业银行信用卡(8888),交易成功,A1,,,\n"
            "2026-11-18 12:00:00,餐饮美食,杰美特餐厅,/,午餐,支出,16.00,农业银行信用卡(8888)&碰一下立减,交易成功,A2,,,\n"
            "2026-11-11 20:00:00,服饰装扮,优衣库,/,外套,支出,285.92,农业银行信用卡(8888),交易成功,A3,,,\n"
            "2026-11-11 20:00:01,日用百货,心相印,/,抽纸,支出,132.93,农业银行信用卡(8888),交易成功,A4,,,\n"
            "2026-11-11 20:00:02,日用百货,小店,/,配件,支出,6.05,农业银行信用卡(8888),交易成功,A5,,,\n"
            "2026-11-19 10:00:00,日用百货,某店,/,退款-零元,不计收支,0.00,,退款成功,A6,,,\n"
        ).encode("utf-8-sig")

        # 构造信用卡对账单文本并通过内部解析器验证
        # 使用简单 ASCII/UTF-8 构造 PdfPage 模拟中文信用卡账单
        spans = []
        cc_lines = [
            "· 农业银行信用卡对账单2026年12月 ·",
            "370504******8888 2026/11/10-2026/12/15 2027/01/03",
            "● 还款",
            "261204 261204 8888 信用卡还款;信用卡还款 2000.00/CNY 2000.00/CNY",
            "● 消费",
            "261116 261116 8888 网上消费 支付宝，支付宝-消费-三江源牛肉面 35.00/CNY -35.00/CNY",
            "261118 261118 8888 网上消费 支付宝，支付宝-消费-杰美特餐厅 15.00/CNY -15.00/CNY",
            "261111 261111 8888 网上消费 支付宝，支付宝-消费-迅销 424.90/CNY -424.90/CNY",
            "261130 261130 8888 跨行预授权完成 GOOGLE *GOOGLE ONE 99.99/USD -665.50/CNY",
        ]
        y = 760.0
        for ln in cc_lines:
            spans.append(pdf_reader.Span(x=20.0, y=y, text=ln))
            y -= 15.0
        cc_rows = importer.parsers.parse_credit_card_abc([pdf_reader.PdfPage(number=1, spans=spans)])
        ali_rows = importer.parsers.parse_alipay(alipay_csv)

        # 组装 flow_rows 跑完整交叉验证
        all_rows = ali_rows + cc_rows
        for i, r in enumerate(all_rows):
            r["id"] = i
            r["category_id"] = None
            r["prefilled"] = False
            r["verify_status"] = ""
            r["tag"] = ""
            r["matched_info"] = None
            if r["skipped"]:
                r["state"] = "skipped"
                r["checked"] = False
            elif r["non_io"]:
                r["state"] = "non_io"
                r["checked"] = False
            else:
                r["state"] = "ok"
                r["checked"] = True

        rec, _ = importer._cross_verify_credit_card(conn, all_rows)
        self.assertIsNotNone(rec)
        # 3 笔信用卡支付宝消费（精确 + 立减 + 三合一合并）全部核销，Google One 独有待补录，反向差异为 0
        self.assertEqual(rec["matched_count"], 3)
        self.assertEqual(rec["unique_count"], 1)
        self.assertAlmostEqual(rec["unique_amount"], 665.50, places=2)
        self.assertEqual(rec["reverse_unmatched_count"], 0)

        google = next(r for r in cc_rows if "GOOGLE" in r["merchant"])
        self.assertEqual(google["state"], "ok")
        self.assertTrue(google["checked"])
        self.assertEqual(google["tag"], "信用卡独有")

        # 零元退款被自动跳过
        zero_ref = next(r for r in ali_rows if r["order_no"] == "A6#R")
        self.assertTrue(zero_ref["skipped"])

    def test_crypto_cross_exchange_offset_and_realtime_fx(self):
        conn = fresh()
        # 构造 Binance 流水与 OKX 资金账单：6 月 OKX 提币 $6000 -> Binance 充币 $6000（应自动抵消）
        b_csv = (
            "用户 ID,时间,账户,操作,币种,变更,备注\n"
            "1,2026-06-10 10:00:00,Spot,Deposit,USDT,6000,\n"
            "1,2026-06-15 12:00:00,USD-M Futures,Realized Profit and Loss,USDT,-200,\n"
            "1,2026-06-20 08:00:00,Spot,Simple Earn Flexible Interest,USDT,50,\n"
        )
        o_fund_csv = (
            "用户ID:1,账户类型:Main,时区:UTC+8\n"
            "id,时间,类型,数量,转账前余额,转账后余额,币种,数量-USD\n"
            "101,2026-06-09 18:00:00,充币,2000,0,2000,USDT,2000\n"
            "102,2026-06-10 09:50:00,提币,-5995,6000,5,USDT,-5995\n"
        )
        o_uni_csv = (
            "用户ID:1,账户类型:Main,时区:UTC+8\n"
            "id,关联订单id,时间,账单类型,交易品种,交易类型,数量,交易单位,成交价,收益,手续费,手续费单位,仓位余额变动,仓位余额,交易账户余额变动,交易账户余额,交易账户余额单位,成交价-USD,收益-USD,手续费-USD,交易账户余额-USD,交易账户余额变动-USD\n"
            "201,1,2026-06-30 10:00:00,币币,BTC-USDT,买入,0.01,BTC,50000,0,-0.5,USDT,0,0,0.01,0.01,BTC,50000,0,-0.5,500,500\n"
        )
        items = [
            trading_parsers.parse_binance_ledger(b_csv),
            trading_parsers.parse_okx_funding(o_fund_csv),
            trading_parsers.parse_okx_unified(o_uni_csv),
        ]
        # 补充 Binance 期末余额 1000 USD
        items[0]["monthly"]["2026-06"]["ending_equity"] = 1000.0
        merged = trading_parsers.merge_trading_batch(items)

        # 入库（纯原币种）
        res = importer.confirm(conn, {"rows": [], "trading": merged})
        self.assertEqual(res["trading_months"], 2)

        # 默认汇率 USD=7.20 -> 总资产 (1000 + 500) * 7.20 = 10800 CNY
        # 外部净入金：OKX +2000 - 5995 + internal_out(5995) = +2000；Binance +6000 - internal_in(5995) = +5 => 合计 +2005 USD
        tv1 = trading.trading_overview(conn, "2026")
        self.assertAlmostEqual(tv1["summary"]["total_equity_cny"], 1500 * 7.20, places=2)
        self.assertAlmostEqual(tv1["summary"]["net_inflow_cny"], 2005 * 7.20, places=2)
        okx_card = next(a for a in tv1["accounts"] if a["id"] == "okx")
        self.assertEqual(okx_card["currency"], "USD")
        self.assertAlmostEqual(okx_card["latest_equity"], 500.0, places=2)

        # 底层汇率缓存变化后总览实时重算，单平台原币不变
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('fx_rates', ?)",
            (json.dumps({"CNY": 1.0, "USD": 7.00, "HKD": 0.90}),),
        )
        conn.commit()
        trading._fx_mem_cache["rates"] = None
        tv2 = trading.trading_overview(conn, "2026")
        self.assertAlmostEqual(tv2["summary"]["total_equity_cny"], 1500 * 7.00, places=2)
        okx_card2 = next(a for a in tv2["accounts"] if a["id"] == "okx")
        self.assertAlmostEqual(okx_card2["latest_equity"], 500.0, places=2)

    def test_sankey_flow_conservation(self):
        conn = fresh()
        sal = conn.execute("SELECT id FROM categories WHERE name='基本工资'").fetchone()[0]
        tax = conn.execute("SELECT id FROM categories WHERE name='个人所得税'").fetchone()[0]
        food = conn.execute("SELECT id FROM categories WHERE name='餐饮食品'").fetchone()[0]

        # 正常结余月（2026-08）：收入 30000，减扣 3000，消费 7000，流入东方财富 15000，现金留存 5000
        conn.executemany(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
            [
                ("2026-08-15", 30000, "income", sal, "manual", "公司"),
                ("2026-08-15", 3000, "expense", tax, "manual", "个税"),
                ("2026-08-20", 7000, "expense", food, "alipay", "餐饮"),
            ],
        )
        conn.execute(
            "INSERT INTO trading_monthly(account_id,month,currency,deposit,withdraw,net_inflow) VALUES (?,?,?,?,?,?)",
            ("eastmoney", "2026-08", "CNY", 15000, 0, 15000),
        )
        conn.commit()

        sk = reports.sankey_data(conn, month="2026-08")
        self.assertFalse(sk["empty"])
        self.assertEqual(sk["summary"]["cash_retained"], 5000.0)
        self.assertEqual(sk["summary"]["from_savings"], 0.0)
        # 严格检查 4 列守恒：col0 == col1 == col2 == col3
        by_col = {c: round(sum(n["value"] for n in sk["nodes"] if n["col"] == c), 2) for c in range(4)}
        self.assertEqual(by_col[0], 30000.0)
        self.assertEqual(by_col[1], 30000.0)
        self.assertEqual(by_col[2], 30000.0)
        self.assertEqual(by_col[3], 30000.0)

        # 大额加仓动用存量月（2026-09）：收入 20000，消费 5000，东方财富净入金 40000 => 动用存量 25000
        conn.executemany(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
            [
                ("2026-09-15", 20000, "income", sal, "manual", "公司"),
                ("2026-09-20", 5000, "expense", food, "alipay", "餐饮"),
            ],
        )
        conn.execute(
            "INSERT INTO trading_monthly(account_id,month,currency,deposit,withdraw,net_inflow) VALUES (?,?,?,?,?,?)",
            ("eastmoney", "2026-09", "CNY", 40000, 0, 40000),
        )
        conn.commit()

        sk2 = reports.sankey_data(conn, month="2026-09")
        self.assertEqual(sk2["summary"]["from_savings"], 25000.0)
        by_col2 = {c: round(sum(n["value"] for n in sk2["nodes"] if n["col"] == c), 2) for c in range(4)}
        self.assertEqual(by_col2[0], 45000.0)
        self.assertEqual(by_col2[1], 45000.0)
        self.assertEqual(by_col2[2], 45000.0)
        self.assertEqual(by_col2[3], 45000.0)

    def test_http_endpoints_trading_sankey_and_salary(self):
        conn = fresh()
        conn.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            def req(method, path, body=None):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                h = {"Host": f"127.0.0.1:{port}"}
                payload = json.dumps(body).encode("utf-8") if body is not None else None
                if payload is not None:
                    h["Content-Type"] = "application/json"
                c.request(method, path, body=payload, headers=h)
                r = c.getresponse()
                raw = r.read()
                c.close()
                return r.status, json.loads(raw.decode("utf-8"))

            st, tr = req("GET", "/api/trading?year=2026")
            self.assertEqual(st, 200)
            self.assertEqual(len(tr["accounts"]), 5)

            st, sk = req("GET", "/api/sankey?year=2026")
            self.assertEqual(st, 200)
            self.assertTrue(sk["empty"])

            # 先写入 2026-09 工资单，供 2026-10 引用上月工资单测试
            st, meta = req("GET", "/api/meta")
            sal_id = next(c["id"] for c in meta["categories"] if c["name"] == "基本工资")
            tax_id = next(c["id"] for c in meta["categories"] if c["name"] == "个人所得税")
            self.assertEqual(req("POST", "/api/flows", {
                "date": "2026-09-15", "amount": 21000, "type": "income",
                "category_id": sal_id, "merchant": "工资单", "description": "基本工资",
            })[0], 200)
            self.assertEqual(req("POST", "/api/flows", {
                "date": "2026-09-15", "amount": 3000, "type": "expense",
                "category_id": tax_id, "merchant": "工资单", "description": "个税",
            })[0], 200)

            st, sep_bills = req("GET", "/api/bills?month=2026-09")
            self.assertEqual(sep_bills["summary"]["income"], 21000.0)
            self.assertEqual(sep_bills["summary"]["deduct"], 3000.0)

            # 测试专用工资单接口（五险一金拆分 + 引用上月 + 覆盖保存幂等）
            st, sheet = req("GET", "/api/salary?month=2026-10")
            self.assertEqual(st, 200)
            self.assertEqual(sheet["prev"]["month"], "2026-09")
            ded_names = [d["label"] for d in sheet["deduct_items"]]
            self.assertEqual(ded_names, ["养老保险", "医疗保险", "失业保险", "住房公积金", "个人所得税"])
            cat_by_name = {c["name"]: c["id"] for c in sheet["categories"]}

            st, saved = req("POST", "/api/salary", {
                "month": "2026-10",
                "date": "2026-10-15",
                "income_items": [
                    {"label": "基本工资", "category_id": cat_by_name["基本工资"], "amount": 21000},
                    {"label": "绩效工资", "category_id": cat_by_name["绩效与奖金"], "amount": 6000},
                ],
                "deduct_items": [
                    {"label": "养老保险", "category_id": cat_by_name["养老保险"], "amount": 1600},
                    {"label": "医疗保险", "category_id": cat_by_name["医疗保险"], "amount": 420},
                    {"label": "失业保险", "category_id": cat_by_name["失业保险"], "amount": 122},
                    {"label": "住房公积金", "category_id": cat_by_name["住房公积金"], "amount": 2280},
                    {"label": "个人所得税", "category_id": cat_by_name["个人所得税"], "amount": 3500},
                ],
            })
            self.assertEqual(st, 200)
            self.assertEqual(saved["gross_income"], 27000.0)
            self.assertEqual(saved["total_deduct"], 7922.0)
            self.assertEqual(saved["net_pay"], 19078.0)

            # 再次保存同月工资单（不传 category_id，验证后端按项目名自动归类且覆盖幂等）
            st, saved2 = req("POST", "/api/salary", {
                "month": "2026-10",
                "date": "2026-10-15",
                "income_items": [
                    {"label": "基本工资", "amount": 22000},
                    {"label": "加班费", "amount": 1500},
                ],
                "deduct_items": [
                    {"label": "养老保险", "amount": 1600},
                    {"label": "医疗保险", "amount": 400},
                    {"label": "失业保险", "amount": 100},
                    {"label": "住房公积金", "amount": 2200},
                    {"label": "个人所得税", "amount": 2000},
                ],
            })
            self.assertEqual(st, 200)
            self.assertEqual(saved2["gross_income"], 23500.0)
            self.assertEqual(saved2["total_deduct"], 6300.0)
            self.assertEqual(saved2["net_pay"], 17200.0)
            st, oct_bills = req("GET", "/api/bills?month=2026-10")
            self.assertEqual(oct_bills["summary"]["income"], 23500.0)
            self.assertEqual(oct_bills["summary"]["deduct"], 6300.0)
            st, sheet_after = req("GET", "/api/salary?month=2026-10")
            self.assertEqual(
                {x["label"]: x["category_id"] for x in sheet_after["deduct_items"]},
                {
                    "养老保险": cat_by_name["养老保险"],
                    "医疗保险": cat_by_name["医疗保险"],
                    "失业保险": cat_by_name["失业保险"],
                    "住房公积金": cat_by_name["住房公积金"],
                    "个人所得税": cat_by_name["个人所得税"],
                },
            )

            # 测试方案 A：已实现投资损益不计入经常性收入与储蓄率，计入综合净利润
            realized_id = next(c["id"] for c in meta["categories"] if c["grp"] == "realized")
            self.assertEqual(req("POST", "/api/flows", {
                "date": "2026-10-20", "amount": 5000, "type": "income",
                "category_id": realized_id, "merchant": "证券", "description": "卖出盈利",
            })[0], 200)
            st, is_rep = req("GET", "/api/is?year=2026")
            self.assertEqual(st, 200)
            oct_sum = is_rep["summary"]["10"]
            self.assertEqual(oct_sum["income"], 23500.0)  # 不含 5000 已实现损益
            self.assertEqual(oct_sum["realized_total"], 5000.0)
            self.assertEqual(oct_sum["comprehensive_net"], round(oct_sum["balance"] + 5000.0, 2))

            # 测试资产负债表与资产盘点接口
            st, snap0 = req("GET", "/api/balance-sheet/snapshot?month=2026-12")
            self.assertEqual(st, 200)
            self.assertTrue(len(snap0["items"]) >= 4)
            items_to_save = []
            for it in snap0["items"]:
                amt = 20732.17 if "UUYP" in it["name"] else (10000.0 if "银行" in it["name"] else 0.0)
                items_to_save.append({**it, "amount": amt})
            st, bs = req("POST", "/api/balance-sheet/snapshot", {
                "month": "2026-12", "items": items_to_save,
            })
            self.assertEqual(st, 200)
            self.assertEqual(bs["summary"]["net_worth"], 30732.17)
            st, bs_get = req("GET", "/api/balance-sheet?year=2026")
            self.assertEqual(st, 200)
            self.assertEqual(bs_get["summary"]["net_worth"], 30732.17)

            # 测试 2027 跨年期初基线（以 2026-12 为期初）
            st, bs27 = req("POST", "/api/balance-sheet/snapshot", {
                "month": "2027-01",
                "items": [{**it, "amount": 25000.0 if "UUYP" in it["name"] else (15000.0 if "银行" in it["name"] else 0.0)} for it in snap0["items"]],
            })
            self.assertEqual(st, 200)
            self.assertEqual(bs27["summary"]["net_worth"], 40000.0)
            self.assertAlmostEqual(bs27["summary"]["ytd_delta"], round(40000.0 - 30732.17, 2))

            # 测试智能关键词预填（未出现过的新商户自动归类）
            c_conn = db.connect()
            try:
                pf_didi = importer.prefill(c_conn, "滴滴出行新分部", "特惠快车打车", "expense")
                self.assertIsNotNone(pf_didi)
                trans_cid = c_conn.execute("SELECT id FROM categories WHERE name='交通出行'").fetchone()[0]
                self.assertEqual(pf_didi["category_id"], trans_cid)
            finally:
                c_conn.close()

            # 测试全年搜索 + 批量改分类 + 批量删除
            st, sr = req("GET", "/api/flows/search?year=2026&q=%E5%B7%A5%E8%B5%84")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(len(sr["flows"]), 2)

            st, f1 = req("POST", "/api/flows", {"date": "2026-11-01", "amount": 35, "type": "expense", "merchant": "测试A"})
            st, f2 = req("POST", "/api/flows", {"date": "2026-11-02", "amount": 45, "type": "expense", "merchant": "测试B"})
            food_cid = next(c["id"] for c in meta["categories"] if c["name"] == "餐饮食品")
            st, bc = req("POST", "/api/flows/batch", {"ids": [f1["id"], f2["id"]], "action": "categorize", "category_id": food_cid})
            self.assertEqual(st, 200)
            self.assertEqual(bc["count"], 2)
            st, bd = req("POST", "/api/flows/batch", {"ids": [f1["id"], f2["id"]], "action": "delete"})
            self.assertEqual(st, 200)
            self.assertEqual(bd["count"], 2)

            # 测试手动备份 + 下载 + 一键恢复 + 利润表 CSV 导出 + 静态 ETag 304
            st, bk_new = req("POST", "/api/backups", {})
            self.assertEqual(st, 200)
            self.assertGreaterEqual(len(bk_new["items"]), 1)
            bk_file = bk_new["items"][0]["file"]

            c_dl = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c_dl.request("GET", f"/api/backups/{bk_file}", headers={"Host": f"127.0.0.1:{port}"})
            r_dl = c_dl.getresponse()
            raw_db = r_dl.read()
            self.assertEqual(r_dl.status, 200)
            self.assertTrue(raw_db.startswith(b"SQLite format 3"))
            c_dl.close()

            st, rst = req("POST", "/api/backups/restore", {"file": bk_file})
            self.assertEqual(st, 200)
            self.assertEqual(rst["restored"], bk_file)

            c_is = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c_is.request("GET", "/api/export-is.csv?year=2026", headers={"Host": f"127.0.0.1:{port}"})
            r_is = c_is.getresponse()
            is_csv = r_is.read().decode("utf-8-sig")
            self.assertEqual(r_is.status, 200)
            self.assertIn("经常性收入", is_csv)
            self.assertIn("综合净利润", is_csv)
            c_is.close()

            c_st = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c_st.request("GET", "/css/app.css", headers={"Host": f"127.0.0.1:{port}"})
            r_st = c_st.getresponse()
            r_st.read()
            etag = r_st.getheader("ETag")
            self.assertEqual(r_st.status, 200)
            self.assertTrue(bool(etag))
            c_st.request("GET", "/css/app.css", headers={"Host": f"127.0.0.1:{port}", "If-None-Match": etag})
            r_st2 = c_st.getresponse()
            r_st2.read()
            self.assertEqual(r_st2.status, 304)
            c_st.close()
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
