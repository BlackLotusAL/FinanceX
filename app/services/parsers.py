"""日常收支账单解析：支付宝 CSV（GBK/UTF-8）、微信 xlsx、农行信用卡 PDF，零第三方依赖。"""
import csv
import io
import re
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

from . import pdf_reader

SOURCE_NAMES = {
    "alipay": "支付宝",
    "wechat": "微信",
    "credit_card": "信用卡",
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
    if name.endswith(".pdf"):
        return "pdf"
    raise ParseError(f"不支持的文件格式：{filename}（支持 CSV、xlsx、PDF）")


def parse(filename: str, data: bytes, passwords: list[str] | None = None):
    kind = detect(filename)
    if kind == "alipay":
        return kind, parse_alipay(data)
    if kind == "wechat":
        return kind, parse_wechat(data)
    try:
        pages = pdf_reader.extract_pages(data, passwords=passwords)
    except pdf_reader.PdfError as e:
        raise ParseError(str(e)) from e
    return "credit_card", parse_credit_card_abc(pages)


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
         skipped=False, non_io=False, reason="", payment_method="",
         channel_hint="", card_last4=""):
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
        "payment_method": payment_method,
        "channel_hint": channel_hint,
        "card_last4": card_last4,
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
        pay_method = col(r, "收/付款方式", "付款方式")

        if "交易关闭" in status:
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "expense",
                            order, status, skipped=True, reason="交易关闭",
                            payment_method=pay_method))
            continue
        refund = "退款" in status or desc.startswith("退款")
        if refund:
            if abs(amount) < 0.005:
                out.append(_row("alipay", date, time, merchant, desc, 0.0, "expense",
                                f"{order}#R" if order else "", status,
                                skipped=True, reason="零元退款",
                                payment_method=pay_method))
                continue
            out.append(_row("alipay", date, time, merchant, desc, -abs(amount), "expense",
                            f"{order}#R" if order else "", status,
                            payment_method=pay_method))
        elif abs(amount) < 0.005:
            out.append(_row("alipay", date, time, merchant, desc, 0.0, "expense",
                            order, status, skipped=True, reason="零元交易（先用后付占位）",
                            payment_method=pay_method))
        elif io_ == "支出":
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "expense",
                            order, status, payment_method=pay_method))
        elif io_ == "收入":
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "income",
                            order, status, payment_method=pay_method))
        else:
            out.append(_row("alipay", date, time, merchant, desc, abs(amount), "expense",
                            order, status, non_io=True, reason="不计收支",
                            payment_method=pay_method))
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
        pay_method = col(r, "支付方式")

        if "关闭" in status or "已撤销" in status:
            out.append(_row("wechat", date, time, merchant, desc, amount, "expense",
                            order, status, skipped=True, reason="交易关闭",
                            payment_method=pay_method))
            continue
        if abs(amount) < 0.005:
            out.append(_row("wechat", date, time, merchant, desc, 0.0, "expense",
                            order, status, skipped=True, reason="零元交易",
                            payment_method=pay_method))
            continue
        if "退款" in ttype:
            out.append(_row("wechat", date, time, merchant, desc or ttype, -amount, "expense",
                            f"{order}#R" if order else "", status,
                            payment_method=pay_method))
            continue
        if ttype == "转账" or io_ in ("/", "", "不计收支"):
            suggested = "income" if io_ == "收入" else "expense"
            reason = ttype or "不计收支"
            out.append(_row("wechat", date, time, merchant, desc or ttype, amount, suggested,
                            order, status, non_io=True, reason=reason,
                            payment_method=pay_method))
            continue
        typ = "expense" if io_ == "支出" else "income"
        out.append(_row("wechat", date, time, merchant, desc or ttype, amount, typ,
                        order, status, payment_method=pay_method))
    return out


# ---------- 农业银行信用卡电子对账单 PDF ----------

_CC_LINE_RE = re.compile(
    r"^(\d{6})\s+(\d{6})\s+(\d{4})\s+(.+?)\s+([-\d,.]+/[A-Z]{3})\s+([-\d,.]+/[A-Z]{3})\s*$"
)
_CC_CYCLE_RE = re.compile(r"(20\d{2}/\d{2}/\d{2})\s*-\s*(20\d{2}/\d{2}/\d{2})")


def _clean_cc_merchant(desc: str) -> tuple[str, str]:
    """从农行信用卡交易描述中提取商户名与渠道提示（alipay/wechat/direct）。"""
    d = re.sub(r"\s+", " ", desc).strip()
    if "支付宝" in d:
        m = re.sub(r"^网上消费(?:退货)?\s*", "", d)
        m = re.sub(r"^支付宝[，,]\s*(?:支付宝-消费-)?", "", m)
        return m.strip() or "支付宝消费", "alipay"
    if "财付通" in d or "微信支付" in d:
        m = re.sub(r"^网上消费(?:退货)?\s*", "", d)
        m = re.sub(r"^财付通[，,]\s*(?:微信支付-)?", "", m)
        return m.strip() or "微信消费", "wechat"
    m = re.sub(r"^(?:网上消费(?:退货)?|跨行预授权完成|跨行消费退货|消费)\s*", "", d)
    m = re.sub(r"^美团支付[，,]\s*", "美团-", m)
    return m.strip() or d, "direct"


def parse_credit_card_abc(pages: list[pdf_reader.PdfPage]):
    """解析农业银行信用卡电子对账单 PDF，返回收支流水列表与账单元数据。"""
    raw_lines = []
    for pg in pages:
        for ln in pg.text_lines(y_tol=2.5):
            raw_lines.append(ln)

    full_text = "\n".join(raw_lines)
    if "信用卡" not in full_text and "Card No" not in full_text:
        raise ParseError("未识别为信用卡电子对账单 PDF")

    cycle_start, cycle_end = "", ""
    cm = _CC_CYCLE_RE.search(full_text)
    if cm:
        cycle_start = cm.group(1).replace("/", "-")
        cycle_end = cm.group(2).replace("/", "-")

    # 逐行解析，并把折行续写的商户名拼回上一笔记录
    section = ""
    records: list[dict] = []
    for ln in raw_lines:
        s = ln.strip()
        if not s:
            continue
        if re.fullmatch(r"\d+/\d+", s):
            continue
        if s.startswith("●"):
            label = s.lstrip("●").strip()
            if label in ("还款", "消费", "退货", "费用", "分期", "取现", "调整", "其他"):
                section = label
            continue
        if any(k in s for k in ("安全用卡提示", "温馨提示", "客服专线", "您的信用卡账户",
                                "交易日期", "T Date", "额度信息", "普通透支额度",
                                "本期应还款额", "最低还款额", "信用卡对账单", "Card No")):
            continue

        m = _CC_LINE_RE.match(s)
        if m:
            tdate, pdate, card4, desc, tran_amt_s, sett_amt_s = m.groups()
            records.append({
                "section": section,
                "tdate": f"20{tdate[:2]}-{tdate[2:4]}-{tdate[4:6]}",
                "pdate": f"20{pdate[:2]}-{pdate[2:4]}-{pdate[4:6]}",
                "card4": card4,
                "desc": desc.strip(),
                "tran_amt_s": tran_amt_s,
                "sett_amt_s": sett_amt_s,
            })
        elif records and not s.startswith("*") and len(s) <= 40:
            # 紧跟上一笔交易的折行商户后缀（如 "有限公" / "LPPAYUSA"）
            if not re.search(r"^\d{4,}|人民币\(CNY\)", s):
                records[-1]["desc"] = (records[-1]["desc"] + s).strip()

    if not records:
        raise ParseError("信用卡对账单中未解析出交易明细")

    out = []
    seq_counter: dict[tuple, int] = {}
    for rec in records:
        tran_val_s, tran_ccy = rec["tran_amt_s"].split("/")
        sett_val_s, sett_ccy = rec["sett_amt_s"].split("/")
        sett_val = _money(sett_val_s)
        desc = rec["desc"]
        sec = rec["section"]

        key_sig = (rec["card4"], rec["tdate"], rec["pdate"], round(sett_val, 2), desc[:18])
        seq = seq_counter.get(key_sig, 0) + 1
        seq_counter[key_sig] = seq
        order_no = f"cc:{rec['card4']}:{rec['tdate']}:{rec['pdate']}:{seq}:{sett_val:.2f}"
        pay_method = f"农业银行信用卡({rec['card4']})"

        extra_ccy = f" [{tran_val_s} {tran_ccy}]" if tran_ccy != sett_ccy else ""
        is_repay = (
            sec == "还款"
            or "信用卡还款" in desc
            or (desc.startswith("转入") and sett_val > 0)
        )
        if is_repay:
            out.append(_row(
                "credit_card", rec["tdate"], "00:00:00",
                "信用卡还款", desc + extra_ccy, abs(sett_val), "expense",
                order_no, "还款", non_io=True, reason="信用卡还款",
                payment_method=pay_method, channel_hint="repay", card_last4=rec["card4"],
            ))
            continue

        merchant, ch_hint = _clean_cc_merchant(desc)
        full_desc = desc + extra_ccy
        if sett_val > 0:
            # 退货或返现（正数入账冲减消费）
            out.append(_row(
                "credit_card", rec["tdate"], "00:00:00",
                merchant, full_desc, -abs(sett_val), "expense",
                f"{order_no}#R", sec or "退货",
                payment_method=pay_method, channel_hint=ch_hint, card_last4=rec["card4"],
            ))
        else:
            out.append(_row(
                "credit_card", rec["tdate"], "00:00:00",
                merchant, full_desc, abs(sett_val), "expense",
                order_no, sec or "消费",
                payment_method=pay_method, channel_hint=ch_hint, card_last4=rec["card4"],
            ))

    # 补充账单周期（若抬头缺省则由首尾交易日期推导）
    if not cycle_start and out:
        dates = sorted(r["date"] for r in out)
        cycle_start, cycle_end = dates[0], dates[-1]
    for r in out:
        r["cycle_start"] = cycle_start
        r["cycle_end"] = cycle_end
    return out
