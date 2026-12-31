"""账单解析：仅支付宝 CSV（GBK/UTF-8）与微信 xlsx，零第三方依赖。"""
import csv
import io
import re
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

SOURCE_NAMES = {
    "alipay": "支付宝",
    "wechat": "微信",
    "manual": "手动",
    "template": "固定收支",
}


class ParseError(Exception):
    pass


def detect(filename: str) -> str:
    name = filename.lower()
    if name.endswith(".csv"):
        return "alipay"
    if name.endswith(".xlsx"):
        return "wechat"
    raise ParseError(f"不支持的文件格式：{filename}（仅支持支付宝 CSV、微信 xlsx）")


def parse(filename: str, data: bytes):
    kind = detect(filename)
    if kind == "alipay":
        return kind, parse_alipay(data)
    return kind, parse_wechat(data)


def _clean(v) -> str:
    if v is None:
        return ""
    return str(v).replace("\t", "").replace("　", " ").strip()


def _money(v) -> float:
    s = _clean(v).replace("¥", "").replace("￥", "").replace(",", "").replace("元", "")
    if not s or s in ("/", "-"):
        return 0.0
    return float(s)


def _date_time(v):
    s = _clean(v)
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d",
    ):
        try:
            d = datetime.strptime(s, fmt)
            return d.strftime("%Y-%m-%d"), d.strftime("%H:%M:%S")
        except ValueError:
            pass
    try:  # Excel 序列日期
        d = datetime(1899, 12, 30) + timedelta(days=float(s))
        return d.strftime("%Y-%m-%d"), d.strftime("%H:%M:%S")
    except ValueError:
        raise ParseError(f"无法识别的日期：{s}")


def _row(source, date, time, merchant, desc, amount, typ, order_no, status,
         skipped=False, non_io=False, reason=""):
    return {
        "source": source,
        "date": date,
        "time": time,
        "merchant": merchant or desc or "—",
        "description": desc,
        "amount": round(amount, 2),
        "type": typ,
        "order_no": order_no,
        "status": status,
        "skipped": skipped,
        "non_io": non_io,
        "skip_reason": reason,
    }


# ---------- 支付宝 CSV ----------

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "gbk", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    raise ParseError("支付宝账单编码无法识别（应为 GBK 或 UTF-8）")


def parse_alipay(data: bytes):
    text = _decode(data)
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if "交易对方" in line and ("交易时间" in line or "交易创建时间" in line):
            start = i
            break
    if start is None:
        raise ParseError("没有找到支付宝账单的表头（交易时间 / 交易对方）")
    body = []
    for line in lines[start:]:
        if line.startswith("---") or line.startswith("===="):
            break
        body.append(line)
    reader = csv.reader(io.StringIO("\n".join(body)))
    header = [_clean(h) for h in next(reader)]
    idx = {h: i for i, h in enumerate(header)}

    def col(r, *names):
        for n in names:
            if n in idx and idx[n] < len(r):
                return _clean(r[idx[n]])
        return ""

    out = []
    for r in reader:
        if not any(_clean(x) for x in r):
            continue
        date, time = _date_time(col(r, "交易时间", "交易创建时间", "付款时间"))
        merchant = col(r, "交易对方")
        desc = col(r, "商品说明", "商品名称")
        io_ = col(r, "收/支")
        status = col(r, "交易状态")
        amount = _money(col(r, "金额", "金额（元）"))
        order = col(r, "交易订单号", "交易号")

        if "交易关闭" in status:
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "expense",
                            order, status, skipped=True, reason="交易关闭"))
            continue
        refund = "退款" in status or desc.startswith("退款")
        if refund:
            out.append(_row("alipay", date, time, merchant, desc, -abs(amount), "expense",
                            f"{order}#R" if order else "", status))
        elif io_ == "支出":
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "expense", order, status))
        elif io_ == "收入":
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "income", order, status))
        else:
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "expense",
                            order, status, non_io=True, reason="不计收支"))
    return out


# ---------- 微信 xlsx ----------

def read_xlsx(data: bytes):
    """纯标准库读取第一个工作表二维列表。"""
    ns = {
        "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    }
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ParseError("微信账单不是有效的 xlsx 文件")
    with z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        first = wb.find("m:sheets/m:sheet", ns)
        if first is None:
            raise ParseError("微信账单中未找到工作表")
        rid = first.get(f"{{{ns['r']}}}id")
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        target = None
        for rel in rels:
            if rel.get("Id") == rid:
                target = rel.get("Target")
                break
        if not target:
            raise ParseError("微信账单工作表索引损坏")
        target = target.lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target
        sheet = ET.fromstring(z.read(target))

    table = []
    for row in sheet.iter(f"{{{ns['m']}}}row"):
        cells = {}
        for c in row.findall("m:c", ns):
            ref = c.get("r", "")
            letters = re.match(r"[A-Z]+", ref)
            if letters:
                ci = 0
                for ch in letters.group(0):
                    ci = ci * 26 + (ord(ch) - 64)
                ci -= 1
            else:
                ci = len(cells)
            t = c.get("t")
            v = c.find("m:v", ns)
            if t == "s" and v is not None:
                val = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{ns['m']}}}t"))
            else:
                val = v.text if v is not None else ""
            cells[ci] = val
        if cells:
            table.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return table


def parse_wechat(data: bytes):
    table = read_xlsx(data)
    start = None
    for i, r in enumerate(table):
        cells = [_clean(x) for x in r]
        if "交易时间" in cells and "交易对方" in cells:
            start = i
            break
    if start is None:
        raise ParseError("没有找到微信账单的表头（交易时间 / 交易对方）")
    header = [_clean(h) for h in table[start]]
    idx = {h: i for i, h in enumerate(header) if h}

    def col(r, *names):
        for n in names:
            if n in idx and idx[n] < len(r):
                return _clean(r[idx[n]])
        return ""

    out = []
    for r in table[start + 1:]:
        if not any(_clean(x) for x in r):
            continue
        date, time = _date_time(col(r, "交易时间"))
        ttype = col(r, "交易类型")
        merchant = col(r, "交易对方")
        desc = col(r, "商品")
        io_ = col(r, "收/支")
        status = col(r, "当前状态")
        amount = abs(_money(col(r, "金额(元)", "金额（元）", "金额")))
        order = col(r, "交易单号")

        if "关闭" in status or "已撤销" in status:
            out.append(_row("wechat", date, time, merchant, desc, amount, "expense",
                            order, status, skipped=True, reason="交易关闭"))
            continue
        if "退款" in ttype:
            out.append(_row("wechat", date, time, merchant, desc or ttype, -amount, "expense",
                            f"{order}#R" if order else "", status))
            continue
        if ttype == "转账" or io_ in ("/", "", "不计收支"):
            suggested = "income" if io_ == "收入" else "expense"
            reason = ttype or "不计收支"
            out.append(_row("wechat", date, time, merchant, desc or ttype, amount, suggested,
                            order, status, non_io=True, reason=reason))
            continue
        typ = "expense" if io_ == "支出" else "income"
        out.append(_row("wechat", date, time, merchant, desc or ttype, amount, typ, order, status))
    return out
