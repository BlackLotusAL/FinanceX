"""支付宝 CSV / 微信 xlsx 解析、非收支跳过、订单号去重与商户预填测试。"""
import base64
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from app import config
from app.services import importer, parsers
from app.storage import db

_tmp = tempfile.mkdtemp()
_seq = [0]


def fresh():
    _seq[0] += 1
    config.DB_PATH = Path(_tmp) / f"imp_{_seq[0]}.db"
    config.BACKUP_DIR = Path(_tmp) / f"imp_bk_{_seq[0]}"
    conn = db.connect()
    db.init(conn)
    return conn


def make_xlsx(rows):
    shared, idx = [], {}

    def si(v):
        if v not in idx:
            idx[v] = len(shared)
            shared.append(v)
        return idx[v]

    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s

    sheet_rows = []
    for ri, r in enumerate(rows, 1):
        cells = "".join(f'<c r="{col(ci)}{ri}" t="s"><v>{si(str(v))}</v></c>' for ci, v in enumerate(r))
        sheet_rows.append(f'<row r="{ri}">{cells}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} {rns}><sheets><sheet name="s" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        z.writestr(
            "xl/sharedStrings.xml",
            f"<sst {ns}>" + "".join(f"<si><t>{escape(s)}</t></si>" for s in shared) + "</sst>",
        )
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(sheet_rows)}</sheetData></worksheet>')
    return buf.getvalue()


class TestParsersAndImport(unittest.TestCase):
    def test_reject_pdf_format(self):
        with self.assertRaises(parsers.ParseError):
            parsers.parse("abc.pdf", b"%PDF-1.4")

    def test_alipay_csv(self):
        csv_text = (
            "支付宝交易明细\n导出时间：2026-10-05\n"
            "------------------------支付宝电子客户回单------------------------\n"
            "交易时间,交易分类,交易对方,对方账号,商品说明,收/支,金额,收/付款方式,交易状态,交易订单号,商家订单号,备注,\n"
            "2026-09-29 19:02:11,餐饮美食,百事德餐饮,x,堂食 2 人,支出,186.00,花呗,交易成功,2026092900001\t,M1\t,,\n"
            "2026-09-20 10:00:00,服饰装扮,某旗舰店,x,退款-风衣,不计收支,129.00,余额宝,退款成功,2026092000002\t,,,\n"
            "2026-09-11 10:00:00,服饰装扮,某旗舰店,x,风衣,支出,129.00,余额宝,交易关闭,2026091100003\t,,,\n"
            "2026-09-25 10:00:00,信用借还,花呗,x,9 月账单还款,不计收支,1486.20,余额宝,还款成功,2026092500004\t,,,\n"
            "2026-09-30 03:00:00,投资理财,余额宝,x,收益发放,收入,12.84,,交易成功,2026093000005\t,,,\n"
        )
        rows = parsers.parse_alipay(csv_text.encode("gbk"))
        by = {r["order_no"]: r for r in rows}
        self.assertEqual((by["2026092900001"]["type"], by["2026092900001"]["amount"]), ("expense", 186.0))
        self.assertEqual((by["2026092000002#R"]["type"], by["2026092000002#R"]["amount"]), ("expense", -129.0))
        self.assertTrue(by["2026091100003"]["skipped"])
        self.assertTrue(by["2026092500004"]["non_io"])
        self.assertEqual((by["2026093000005"]["type"], by["2026093000005"]["amount"]), ("income", 12.84))

    def test_wechat_xlsx(self):
        data = make_xlsx([
            ["微信支付账单明细"], ["微信昵称：[x]"], [],
            ["交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)", "支付方式", "当前状态", "交易单号"],
            ["2026-09-18 12:30:00", "商户消费", "美团外卖", "黄焖鸡", "支出", "¥32.50", "零钱", "支付成功", "4200001"],
            ["2026-09-14 09:00:00", "转账", "房东王先生", "微信转账", "支出", "¥4,200.00", "零钱", "对方已收钱", "1000002"],
            ["2026-09-19 09:00:00", "美团外卖-退款", "美团外卖", "退款", "收入", "¥10.00", "零钱", "已全额退款", "4200003"],
            ["2026-09-20 09:00:00", "零钱提现", "招商银行", "/", "/", "¥100.00", "零钱", "提现已到账", "4200004"],
        ])
        rows = parsers.parse_wechat(data)
        self.assertEqual((rows[0]["type"], rows[0]["amount"], rows[0]["non_io"]), ("expense", 32.5, False))
        self.assertEqual((rows[1]["non_io"], rows[1]["amount"]), (True, 4200.0))
        self.assertEqual((rows[2]["type"], rows[2]["amount"]), ("expense", -10.0))
        self.assertTrue(rows[3]["non_io"])

    def test_preview_prefill_uncategorized_and_dedup(self):
        conn = fresh()
        food = conn.execute("SELECT id FROM categories WHERE name='餐饮食品'").fetchone()[0]
        conn.execute(
            "INSERT INTO flows(date,amount,type,category_id,source,merchant) VALUES (?,?,?,?,?,?)",
            ("2026-08-20", 35.0, "expense", food, "manual", "老乡鸡"),
        )
        conn.commit()
        csv_bytes = (
            "交易时间,交易对方,商品说明,收/支,金额,交易状态,交易订单号\n"
            "2026-09-10 12:00:00,老乡鸡,午餐,支出,28.00,交易成功,A1\n"
            "2026-09-11 12:00:00,陌生小店,杂货,支出,50.00,交易成功,A2\n"
            "2026-09-12 12:00:00,余额宝,转入,不计收支,2000.00,交易成功,A3\n"
        ).encode("gbk")
        files = [{"name": "alipay.csv", "data": base64.b64encode(csv_bytes).decode()}]
        pv = importer.preview(conn, files)
        by = {r["order_no"]: r for r in pv["rows"]}
        self.assertEqual((by["A1"]["state"], by["A1"]["checked"], by["A1"]["category_id"]), ("ok", True, food))
        self.assertEqual((by["A2"]["state"], by["A2"]["checked"], by["A2"]["category_id"]), ("ok", True, None))
        self.assertEqual((by["A3"]["state"], by["A3"]["checked"]), ("non_io", False))
        self.assertEqual(pv["stats"]["uncategorized"], 1)

        # 允许未分类直接入账，并自动备份
        res = importer.confirm(conn, [r for r in pv["rows"] if r["checked"]])
        self.assertEqual(res["count"], 2)
        self.assertTrue(any(config.BACKUP_DIR.glob("import-*.db")))

        # 再次预览：A1/A2 按订单号拦截
        pv2 = importer.preview(conn, files)
        by2 = {r["order_no"]: r for r in pv2["rows"]}
        self.assertEqual(by2["A1"]["state"], "duplicate")
        self.assertEqual(by2["A2"]["state"], "duplicate")
        self.assertEqual(by2["A3"]["state"], "non_io")


if __name__ == "__main__":
    unittest.main()
