"""统一多渠道内容嗅探与 5 大交易账户解析聚合器（零外部依赖）。

支持交易渠道：
- eastmoney   (CNY)：东方财富证券电子对账单 PDF（支持加密）
- zabank      (HKD)：ZA Bank 综合月结单 PDF + 投资月结单 PDF
- binance     (USD)：Binance 账户结单 PDF + 交易流水 CSV + 现货/合约 CSV
- okx         (USD)：OKX 统一交易账单 CSV + 资金账单 CSV + 持仓历史 CSV
- alipay_fund (CNY)：蚂蚁基金交易明细 PDF

所有金额均以各平台原币种存储与聚合，不在解析阶段提前折算人民币。
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from datetime import datetime

from . import parsers, pdf_reader

_STABLES = {"USDT", "USDC", "U", "USD1", "FDUSD", "BUSD", "TUSD", "DAI"}
_EN_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}

FILE_KIND_LABELS = {
    "alipay": "支付宝交易明细",
    "wechat": "微信支付账单",
    "credit_card": "农业银行信用卡对账单",
    "eastmoney_stmt": "东方财富对账单",
    "zabank_bank": "ZA Bank 银行月结单",
    "zabank_invest": "ZA Bank 投资月结单",
    "binance_stmt": "Binance 账户结单",
    "binance_ledger": "Binance 交易流水",
    "binance_spot": "Binance 现货历史",
    "binance_futures": "Binance 合约历史",
    "okx_unified": "OKX 统一交易账单",
    "okx_funding": "OKX 资金账单",
    "okx_positions": "OKX 持仓历史",
    "alipay_fund": "蚂蚁基金交易明细",
    "alipay_fund_asset": "蚂蚁基金资产证明",
}


def _fnum(s: str | None) -> float:
    if not s:
        return 0.0
    t = str(s).strip().lstrip("\ufeff")
    t = t.replace(",", "").replace("$", "").replace("¥", "").replace("￥", "").replace(" ", "")
    if not t or t in ("--", "-", "/", "N/A"):
        return 0.0
    m = re.match(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", t)
    return float(m.group(0)) if m else 0.0


def _decode_csv_text(data: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "gbk", "gb18030"):
        try:
            return data.decode(enc), ("UTF-8" if enc == "utf-8-sig" else "GBK")
        except UnicodeDecodeError:
            pass
    raise parsers.ParseError("CSV 编码无法识别（应为 UTF-8 或 GBK）")


def _parse_en_date(s: str) -> str:
    """将 '01 Nov 2026' 或 'December 30, 2026' 转为 YYYY-MM-DD。"""
    s = s.strip()
    m = re.match(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", s)
    if m:
        d, mon, y = int(m.group(1)), _EN_MONTHS.get(m.group(2).lower(), 0), int(m.group(3))
        if mon:
            return f"{y:04d}-{mon:02d}-{d:02d}"
    m2 = re.match(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", s)
    if m2:
        mon, d, y = _EN_MONTHS.get(m2.group(1).lower(), 0), int(m2.group(2)), int(m2.group(3))
        if mon:
            return f"{y:04d}-{mon:02d}-{d:02d}"
    return ""


def _empty_month(account_id: str, month: str, currency: str) -> dict:
    return {
        "account_id": account_id,
        "month": month,
        "currency": currency,
        "deposit": 0.0,
        "withdraw": 0.0,
        "net_inflow": 0.0,
        "realized_pnl": 0.0,
        "yield_income": 0.0,
        "fees": 0.0,
        "funding_fee": 0.0,
        "trade_count": 0,
        "trade_volume": 0.0,
        "ending_equity": None,
        "cash_balance": None,
        "invest_value": None,
        "breakdown": {},
        "metrics": {},
        "transfer_events": [],  # 供跨所互转检测（不直接入库，汇总至 metrics）
    }


# ---------- 统一内容嗅探与分发 ----------

def sniff_and_parse(filename: str, data: bytes, passwords: list[str] | None = None) -> dict:
    """自动识别文件所属渠道与类型并解析。

    返回 dict:
      - domain: 'flow' | 'trading'
      - kind: FILE_KIND_LABELS 的键
      - encoding: CSV 编码（可选）
      - rows: 当 domain=='flow' 时的流水列表
      - trading: 当 domain=='trading' 时的解析结果（account_id, monthly, holdings, summary）
    """
    low = filename.lower()
    if low.endswith(".xlsx"):
        rows = parsers.parse_wechat(data)
        return {"domain": "flow", "kind": "wechat", "encoding": "", "rows": rows}

    if low.endswith(".csv"):
        text, enc = _decode_csv_text(data)
        head_lines = text.splitlines()[:30]
        header_sets = [
            {cell.strip().lstrip("\ufeff") for cell in row if cell is not None}
            for row in csv.reader(io.StringIO("\n".join(head_lines)))
            if row
        ]
        def _has_cols(*required: str) -> bool:
            req = set(required)
            return any(req.issubset(cols) for cols in header_sets)

        if any("交易对方" in cols and ("交易时间" in cols or "交易创建时间" in cols) for cols in header_sets):
            return {"domain": "flow", "kind": "alipay", "encoding": enc, "rows": parsers.parse_alipay(data)}
        if _has_cols("账户", "操作", "币种", "变更"):
            return {"domain": "trading", "kind": "binance_ledger", "encoding": enc, "trading": parse_binance_ledger(text)}
        if _has_cols("代币名称/币种名称/币对", "已实现利润"):
            return {"domain": "trading", "kind": "binance_futures", "encoding": enc, "trading": parse_binance_futures(text)}
        if _has_cols("订单编号", "时间", "交易对", "方向", "价格", "已执行"):
            return {"domain": "trading", "kind": "binance_spot", "encoding": enc, "trading": parse_binance_spot(text)}
        if _has_cols("账单类型", "交易品种", "交易类型", "交易账户余额-USD"):
            return {"domain": "trading", "kind": "okx_unified", "encoding": enc, "trading": parse_okx_unified(text)}
        if _has_cols("转账前余额", "转账后余额", "币种", "数量-USD"):
            return {"domain": "trading", "kind": "okx_funding", "encoding": enc, "trading": parse_okx_funding(text)}
        if _has_cols("仓位创建时间", "仓位更新时间", "强平清算费"):
            return {"domain": "trading", "kind": "okx_positions", "encoding": enc, "trading": parse_okx_positions(text)}
        raise parsers.ParseError(f"无法识别 CSV 账单格式：{filename}")

    if low.endswith(".pdf"):
        pages = pdf_reader.extract_pages(data, passwords=passwords)
        sample = "\n".join(pg.text() for pg in pages[:2])
        if "东方财富证券" in sample or "股票明细对账单" in sample:
            return {"domain": "trading", "kind": "eastmoney_stmt", "encoding": "PDF", "trading": parse_eastmoney_pdf(pages)}
        if "Investment Account Monthly Statement" in sample or "投资账户月结单" in sample:
            return {"domain": "trading", "kind": "zabank_invest", "encoding": "PDF", "trading": parse_zabank_invest_pdf(pages)}
        if "ZA Bank" in sample or "众安银" in sample or "CONSOLIDATED MONTHLY STATEMENT" in sample:
            return {"domain": "trading", "kind": "zabank_bank", "encoding": "PDF", "trading": parse_zabank_bank_pdf(pages)}
        if "ACCOUNT STATEMENT" in sample and "Binance" in sample:
            return {"domain": "trading", "kind": "binance_stmt", "encoding": "PDF", "trading": parse_binance_stmt_pdf(pages)}
        if ("蚂蚁（杭州）基金" in sample or "蚂蚁(杭州)基金" in sample or "基金资产证明" in sample) and "资产证明" in sample:
            return {"domain": "trading", "kind": "alipay_fund_asset", "encoding": "PDF", "trading": parse_alipay_fund_asset_pdf(pages)}
        if "蚂蚁（杭州）基金" in sample or "蚂蚁(杭州)基金" in sample or "基金交易明细" in sample:
            return {"domain": "trading", "kind": "alipay_fund", "encoding": "PDF", "trading": parse_alipay_fund_pdf(pages)}
        if ("信用卡" in sample or "农业银行信用卡" in sample or "Statement Cycle" in sample
                or re.search(r"\d{6}\s+\d{6}\s+\d{4}\s+.*CNY", sample)):
            return {"domain": "flow", "kind": "credit_card", "encoding": "PDF", "rows": parsers.parse_credit_card_abc(pages)}
        raise parsers.ParseError(f"无法识别 PDF 账单类型：{filename}")

    raise parsers.ParseError(f"不支持的文件格式：{filename}（仅支持 CSV、xlsx、PDF）")


# ---------- 1. 东方财富证券 PDF ----------

def parse_eastmoney_pdf(pages: list[pdf_reader.PdfPage]) -> dict:
    p1_lines = pages[0].text_lines(y_tol=2.5)
    p1_text = "\n".join(p1_lines)

    # 提取打印日期或区间终止日作为快照日期
    as_of = ""
    pm = re.search(r"打印日期[：:]\s*(\d{4}-\d{2}-\d{2})", p1_text)
    if pm:
        as_of = pm.group(1)
    qm = re.search(r"查询区间[：:]\s*(\d{4}/\d{2}/\d{2})-(\d{4}/\d{2}/\d{2})", p1_text)
    if not as_of and qm:
        as_of = qm.group(2).replace("/", "-")
    # 如果打印日期为次年 1 月 1 日且区间覆盖上一年，月末快照归属到上一年 12 月
    snap_month = as_of[:7] if as_of else ""
    if as_of.endswith("-01-01") and qm and qm.group(1).endswith("/01/01"):
        prev_year = int(as_of[:4]) - 1
        snap_month = f"{prev_year:04d}-12"

    def _pick_rmb(label: str) -> float | None:
        m = re.search(label + r"\(RMB\)[：:]\s*([-\d,.]+)", p1_text)
        return _fnum(m.group(1)) if m else None

    sec_val = _pick_rmb("证券市值")
    tot_asset = _pick_rmb("总资产")
    cash_bal = _pick_rmb("资金余额")
    cash_avail = _pick_rmb("资金可用")
    avg20 = _pick_rmb("前20个交易日日均资产")
    # 东方财富天天宝资金计入「资金可用」，因此现金类资产取 max(资金余额, 资金可用)
    cash_eff = cash_avail if (cash_avail is not None and cash_avail > (cash_bal or 0)) else (cash_bal or 0.0)

    # 解析首页「汇总股票资料」持仓表
    holdings: list[dict] = []
    in_holdings = False
    for ln in p1_lines:
        if "汇总股票资料" in ln:
            in_holdings = True
            continue
        if "资金流水明细" in ln:
            in_holdings = False
            break
        if not in_holdings or "交易市场" in ln:
            continue
        # 例：深市A股 002985 北摩高科 200 24.820 29.770 4964.00
        hm = re.match(
            r"^(深市A股|沪市A股|沪港通|深港通|北交所|基金|债券)\s+(\w+)\s+(.+?)\s+"
            r"([-\d,.]+)\s+([-\d,.]+)\s+([-\d,.]+)\s+([-\d,.]+)$",
            ln.strip(),
        )
        if hm:
            mkt, code, name, qty_s, price_s, cost_s, mv_s = hm.groups()
            qty, price, cost, mv = _fnum(qty_s), _fnum(price_s), _fnum(cost_s), _fnum(mv_s)
            acls = "etf" if "ETF" in name.upper() else ("stock_hk" if "港通" in mkt else "stock_a")
            upnl = round((price - cost) * qty, 2) if cost > 0 else None
            holdings.append({
                "account_id": "eastmoney",
                "as_of": as_of or f"{snap_month}-31",
                "asset_class": acls,
                "symbol": code,
                "name": name.strip(),
                "quantity": qty,
                "currency": "CNY",
                "price": price,
                "cost_price": cost,
                "market_value": round(mv, 2),
                "unrealized_pnl": upnl,
                "extra": {"market": mkt},
            })

    # 解析全页「资金流水明细」按月聚合
    monthly: dict[str, dict] = {}
    for pg in pages:
        for grp in pg.lines(y_tol=2.5):
            cells = [s.text.strip() for s in grp if s.text.strip()]
            if len(cells) < 7 or not re.fullmatch(r"\d{8}", cells[0]):
                continue
            ymd = cells[0]
            ym = f"{ymd[:4]}-{ymd[4:6]}"
            btype = cells[1]
            # 正常证券行有 11 列，非证券行（如银行转证券、天天宝）缺少证券代码/名称共 9 列
            # 无论 9 列还是 11 列，末尾 7 列固定是：成交数量 成交价格 总发生金额 手续费 印花税 过户费 资金余额
            tail = cells[-7:]
            total_amt = _fnum(tail[2])
            fee = abs(_fnum(tail[3])) + abs(_fnum(tail[4])) + abs(_fnum(tail[5]))

            ms = monthly.setdefault(ym, _empty_month("eastmoney", ym, "CNY"))
            if btype == "银行转证券":
                ms["deposit"] += abs(total_amt)
            elif btype == "证券转银行":
                ms["withdraw"] += abs(total_amt)
            elif btype in ("证券买入", "证券卖出"):
                ms["trade_count"] += 1
                ms["trade_volume"] += abs(total_amt)
                ms["fees"] += fee
            elif btype in ("红利入账", "利息归本", "OTC现金宝调账入"):
                ms["yield_income"] += total_amt
            else:
                ms["fees"] += fee

    for ym, ms in monthly.items():
        ms["net_inflow"] = round(ms["deposit"] - ms["withdraw"], 2)

    if snap_month and tot_asset is not None:
        ms = monthly.setdefault(snap_month, _empty_month("eastmoney", snap_month, "CNY"))
        ms["ending_equity"] = round(tot_asset, 2)
        ms["cash_balance"] = round(cash_eff, 2)
        ms["invest_value"] = round(sec_val or 0.0, 2)
        ms["breakdown"] = {
            "证券市值": round(sec_val or 0.0, 2),
            "可用资金/天天宝": round(cash_eff, 2),
        }
        if avg20 is not None:
            ms["metrics"]["avg_20d_asset"] = round(avg20, 2)

    return {
        "kind": "eastmoney_stmt",
        "account_id": "eastmoney",
        "currency": "CNY",
        "monthly": monthly,
        "holdings": holdings,
        "as_of": as_of,
    }


# ---------- 2. ZA Bank 银行综合月结单 & 投资月结单 PDF ----------

def parse_zabank_bank_pdf(pages: list[pdf_reader.PdfPage]) -> dict:
    p1_lines = pages[0].text_lines(y_tol=2.5)
    p1_text = "\n".join(p1_lines)

    # 周期：01 Nov 2026 - 30 Nov 2026
    ym = ""
    pm = re.search(r"(\d{2}\s+[A-Za-z]{3}\s+\d{4})\s*[-—–]\s*(\d{2}\s+[A-Za-z]{3}\s+\d{4})", p1_text)
    if pm:
        end_d = _parse_en_date(pm.group(2))
        ym = end_d[:7]
    if not ym:
        raise parsers.ParseError("ZA Bank 综合月结单未识别到账单月份")

    closing = 0.0
    for i, ln in enumerate(p1_lines):
        if "Closing Balance" in ln and i + 1 < len(p1_lines):
            closing = _fnum(p1_lines[i + 1])
            break

    breakdown: dict[str, float] = {}
    for key, lbl in (
        (r"HKD Savings[^\d]*\([^)]*\)\s*([-\d,.]+)", "港元活期"),
        (r"FCY Savings[^\d]*\([^)]*\)\s*([-\d,.]+)", "外币活期"),
        (r"HKD Time Deposit[^\d]*\([^)]*\)\s*([-\d,.]+)", "港元定期"),
    ):
        bm = re.search(key, p1_text)
        if bm:
            v = _fnum(bm.group(1))
            if v > 0:
                breakdown[lbl] = round(v, 2)

    ms = _empty_month("zabank", ym, "HKD")
    ms["cash_balance"] = round(closing, 2)
    ms["breakdown"] = breakdown

    # 解析交易历史：仅统计外部转入/转出、活期利息、银行卡手续费（排除内部买股/买基划转）
    # 通过坐标判断 Deposit 列 vs Withdrawal 列
    cur_ccy = "HKD"
    dep_x, wd_x = None, None
    for pg in pages:
        for grp in pg.lines(y_tol=2.5):
            joined = " ".join(s.text.strip() for s in grp)
            if "HKD Savings" in joined and "Transaction" not in joined and "%" not in joined:
                cur_ccy = "HKD"
            elif re.match(r"^USD\s+美元", joined):
                cur_ccy = "USD"
            elif re.match(r"^CNY\s+人民币", joined):
                cur_ccy = "CNY"
            elif "Deposit" in joined and "Withdrawal" in joined and "Balance" in joined:
                for sp in grp:
                    if "Deposit" in sp.text:
                        dep_x = sp.x
                    elif "Withdrawal" in sp.text:
                        wd_x = sp.x
                continue

            if not re.match(r"^\d{2}\s+[A-Za-z]{3}\s+\d{4}\b", joined):
                continue
            if "Opening balance" in joined or "Maturity" in joined or "do not renew" in joined:
                continue

            # 取该行内数值（最后一个为结余，倒数第二个为发生额）
            num_spans = [s for s in grp if re.fullmatch(r"[\d,]+\.\d{2}", s.text.strip())]
            if len(num_spans) < 2:
                continue
            amt_span = num_spans[-2]
            amt = _fnum(amt_span.text)
            # 若为外币活期账户下的外部流水，先按约略 HKD 联系汇率 7.8 仅用于银行内多币种小计（主要是 HKD）
            scale = 7.80 if cur_ccy == "USD" else (1.08 if cur_ccy == "CNY" else 1.0)
            amt_hkd = amt * scale
            is_dep = True
            if dep_x is not None and wd_x is not None:
                is_dep = abs(amt_span.x - dep_x) <= abs(amt_span.x - wd_x)

            low = joined.lower()
            if "interest" in low or "利息" in joined:
                ms["yield_income"] += amt_hkd
            elif "dividend" in low or "股息" in joined:
                ms["yield_income"] += amt_hkd
            elif "handling fee" in low or "手续费" in joined:
                ms["fees"] += amt_hkd
            elif any(k in low for k in ("inward fund transfer", "local transfer", "fps transfer", "outward", "remittance")):
                if is_dep:
                    ms["deposit"] += amt_hkd
                else:
                    ms["withdraw"] += amt_hkd

    ms["net_inflow"] = round(ms["deposit"] - ms["withdraw"], 2)
    return {"kind": "zabank_bank", "account_id": "zabank", "currency": "HKD", "monthly": {ym: ms}, "holdings": [], "as_of": f"{ym}-28"}


def parse_zabank_invest_pdf(pages: list[pdf_reader.PdfPage]) -> dict:
    p1_lines = pages[0].text_lines(y_tol=2.5)
    p1_text = "\n".join(p1_lines)

    ym, end_d = "", ""
    pm = re.search(r"(\d{2}\s+[A-Za-z]{3}\s+\d{4})\s*[—–-]\s*(\d{2}\s+[A-Za-z]{3}\s+\d{4})", p1_text)
    if pm:
        end_d = _parse_en_date(pm.group(2))
        ym = end_d[:7]
    if not ym:
        raise parsers.ParseError("ZA Bank 投资月结单未识别到账单月份")

    tot_hkd = 0.0
    tm = re.search(r"Total Amount[^:：]*[:：]\s*(?:\d+\s+)?HKD\s*([-\d,.]+)", p1_text)
    if tm:
        tot_hkd = _fnum(tm.group(1))

    # 解析首页及后续页的 Investment Holdings 持仓表
    holdings: list[dict] = []
    breakdown: dict[str, float] = defaultdict(float)
    in_hold = False
    sec_cls = "fund"
    pending_name = ""
    for pg in pages:
        lines = pg.text_lines(y_tol=2.5)
        for ln in lines:
            if "Investment Holdings" in ln or "投资账户持仓" in ln:
                in_hold = True
                continue
            if "Confirmed Transaction" in ln or "已确认交易" in ln:
                in_hold = False
                break
            if not in_hold:
                continue
            if "Fund 基金" in ln:
                sec_cls = "fund"; pending_name = ""; continue
            if "US Market" in ln:
                sec_cls = "stock_us"; pending_name = ""; continue
            if "HK Market" in ln:
                sec_cls = "stock_hk"; pending_name = ""; continue
            if any(k in ln for k in ("Opening Balance", "基金名称", "股票名称", "Market Value", "Statement Date",
                                     "Account Number", "Total Amount", "ZA Bank Limited", "bank.za.group",
                                     "P.", "Investment Account", "CHEN XINWEI", "中国内地", "龙湖冠寓", "Stock 股票")):
                continue

            # 数值行模式：[名称可选] <opening> <closing> <USD|HKD|CNY> <price> <mv> <mv_hkd>
            hm = re.search(
                r"^(?:(.*?)\s+)?([\d,.]+)\s+([\d,.]+)\s+(USD|HKD|CNY)\s+([\d,.]+)\s+([\d,.]+)\s+([\d,.]+)\s*$",
                ln.strip(),
            )
            if hm:
                prefix, _open_b, close_b, ccy, price_s, mv_s, mv_hkd_s = hm.groups()
                qty = _fnum(close_b)
                mv_hkd = _fnum(mv_hkd_s)
                name = ((prefix or "").strip() or pending_name).strip()
                pending_name = ""
                if qty <= 0 and mv_hkd <= 0:
                    continue
                sym = ""
                sm = re.match(r"^([A-Z0-9]{2,6})\s+(.+)$", name)
                if sm and sec_cls != "fund":
                    sym, name = sm.group(1), sm.group(2)
                holdings.append({
                    "account_id": "zabank",
                    "as_of": end_d or f"{ym}-28",
                    "asset_class": sec_cls,
                    "symbol": sym,
                    "name": name or sym or "ZA 持仓",
                    "quantity": qty,
                    "currency": ccy,
                    "price": _fnum(price_s),
                    "cost_price": None,
                    "market_value": round(_fnum(mv_s), 2),
                    "unrealized_pnl": None,
                    "extra": {"market_value_hkd": round(mv_hkd, 2)},
                })
                cls_lbl = {"fund": "美元/货币基金", "stock_us": "美股", "stock_hk": "港股"}.get(sec_cls, "其他投资")
                breakdown[cls_lbl] += mv_hkd
            else:
                # 基金名称常独立占一行位于数值行上方
                if len(ln.strip()) >= 3 and not ln.strip().startswith("Market"):
                    pending_name = ln.strip()

    # 解析已确认交易笔数、成交额与费用
    trade_count = 0
    trade_vol_hkd = 0.0
    fees_hkd = 0.0
    in_tx = False
    tx_ccy = "HKD"
    for pg in pages:
        for ln in pg.text_lines(y_tol=2.5):
            if "Confirmed Transaction" in ln or "已确认交易" in ln:
                in_tx = True
                continue
            if "Fund Pending Transaction" in ln or "Income and Charges" in ln:
                in_tx = False
                continue
            if not in_tx:
                continue
            if "Currency 币种: USD" in ln:
                tx_ccy = "USD"
            elif "Currency 币种: HKD" in ln:
                tx_ccy = "HKD"
            # 基金交易行：06 Nov 2026 ... 57.1950 USD 12.24006 0.00 700.07
            fm = re.search(r"^\d{2}\s+[A-Za-z]{3}\s+\d{4}.*\b(USD|HKD|CNY)\s+[\d,.]+\s+([\d,.]+)\s+([\d,.]+)\s*$", ln)
            if fm:
                ccy, fee_s, amt_s = fm.groups()
                scale = 7.80 if ccy == "USD" else 1.0
                trade_count += 1
                trade_vol_hkd += _fnum(amt_s) * scale
                fees_hkd += _fnum(fee_s) * scale
                continue
            # 股票交易行含 BUY 买入 / SELL 卖出，随后紧跟 Platform Fee / Commission
            if re.search(r"\b(BUY\s+买入|SELL\s+卖出)\b", ln):
                trade_count += 1
                nums = re.findall(r"[\d,]+\.\d{2}", ln)
                if nums:
                    scale = 7.80 if tx_ccy == "USD" else 1.0
                    trade_vol_hkd += _fnum(nums[-1]) * scale
            elif "Platform Fee" in ln or "Commission" in ln or "Stamp Duty" in ln:
                nums = re.findall(r"[\d,]+\.\d{2}", ln)
                if nums:
                    scale = 7.80 if tx_ccy == "USD" else 1.0
                    fees_hkd += _fnum(nums[-1]) * scale

    ms = _empty_month("zabank", ym, "HKD")
    ms["invest_value"] = round(tot_hkd, 2)
    ms["trade_count"] = trade_count
    ms["trade_volume"] = round(trade_vol_hkd, 2)
    ms["fees"] = round(fees_hkd, 2)
    ms["breakdown"] = {k: round(v, 2) for k, v in breakdown.items() if v > 0}
    return {
        "kind": "zabank_invest",
        "account_id": "zabank",
        "currency": "HKD",
        "monthly": {ym: ms},
        "holdings": holdings,
        "as_of": end_d or f"{ym}-28",
    }


# ---------- 3. Binance（PDF 账户结单 + CSV 流水/现货/合约） ----------

def parse_binance_stmt_pdf(pages: list[pdf_reader.PdfPage]) -> dict:
    p1 = pages[0].text()
    p2_lines = pages[1].text_lines(y_tol=2.5) if len(pages) > 1 else []
    p2 = "\n".join(p2_lines)

    # 报告期末日期
    as_of = ""
    pm = re.search(r"([A-Za-z]+\s+\d{1,2},\s*\d{4})\s*-\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})", p1)
    if pm:
        as_of = _parse_en_date(pm.group(2))
    ym = as_of[:7] if as_of else ""

    open_m = re.search(r"opening total account value:\s*([-\d,.]+)\s*USD", p1, re.I)
    tot_m = re.search(r"Total Account Value \(Net of Debt\):\s*([-\d,.]+)\s*USD", p1, re.I)
    tot_val = _fnum(tot_m.group(1)) if tot_m else 0.0
    open_val = _fnum(open_m.group(1)) if open_m else 0.0

    # 子钱包金额（Page 2）
    wallet_names = ["Funding", "Spot & Margin", "Futures", "Options", "Earn", "Stock", "Alpha"]
    breakdown: dict[str, float] = {}
    for i, ln in enumerate(p2_lines):
        if "Funding" in ln and "Spot & Margin" in ln and "Earn" in ln and i + 1 < len(p2_lines):
            vals = re.findall(r"([-\d,.]+)\s*USD", p2_lines[i + 1])
            for wn, vs in zip(wallet_names, vals):
                v = _fnum(vs)
                if abs(v) > 0.005:
                    breakdown[wn] = round(v, 2)
            break

    # Top 资产持仓（Page 2）
    holdings: list[dict] = []
    in_assets = False
    cur_sym = ""
    for ln in p2_lines:
        if "Symbol Quantity" in ln:
            in_assets = True
            continue
        if ln.startswith("Page "):
            in_assets = False
            continue
        if not in_assets:
            continue
        # 例：U / 8,222.555022 0.000000 / 8,222.555022 $1.000840 ... $8,229.46 $0.00 / $8,229.46
        if re.fullmatch(r"[A-Z0-9_]{1,12}", ln.strip()):
            cur_sym = ln.strip()
            continue
        vm = re.match(
            r"^([\d,.]+)\s+[-\d,.]+\s*/\s*[-\d,.]+\s+\$([\d,.]+)\s+\$[-\d,.]+\s*/\s*\$[-\d,.]+\s+\$([\d,.]+)",
            ln.strip(),
        )
        if vm and cur_sym:
            qty, price, val = _fnum(vm.group(1)), _fnum(vm.group(2)), _fnum(vm.group(3))
            holdings.append({
                "account_id": "binance",
                "as_of": as_of or f"{ym}-30",
                "asset_class": "crypto",
                "symbol": cur_sym,
                "name": cur_sym,
                "quantity": qty,
                "currency": "USD",
                "price": price,
                "cost_price": None,
                "market_value": round(val, 2),
                "unrealized_pnl": None,
                "extra": {},
            })
            cur_sym = ""

    monthly: dict[str, dict] = {}
    if ym:
        ms = _empty_month("binance", ym, "USD")
        ms["ending_equity"] = round(tot_val, 2)
        cash_w = round(breakdown.get("Spot & Margin", 0.0) + breakdown.get("Funding", 0.0), 2)
        # 所有其余钱包（Earn / Futures / Options / Stock / Alpha 等）归入 invest_value，确保与 ending_equity 严格对平
        ms["cash_balance"] = round(min(ms["ending_equity"], max(0.0, cash_w)), 2)
        ms["invest_value"] = round(max(0.0, ms["ending_equity"] - ms["cash_balance"]), 2)
        ms["breakdown"] = breakdown
        ms["metrics"]["opening_equity_period"] = round(open_val, 2)
        monthly[ym] = ms

    return {"kind": "binance_stmt", "account_id": "binance", "currency": "USD", "monthly": monthly, "holdings": holdings, "as_of": as_of}


def parse_binance_ledger(text: str) -> dict:
    """解析 Binance 交易流水 CSV（按月聚合充提、盈亏、理财利息、手续费与资金费）。"""
    reader = csv.DictReader(io.StringIO(text))
    monthly: dict[str, dict] = {}
    approx_px = {"BNB": 600.0, "BTC": 60000.0, "ETH": 2500.0}
    for r in reader:
        ts = (r.get("时间") or "").strip()
        if len(ts) < 10:
            continue
        ym = ts[:7]
        op = (r.get("操作") or "").strip()
        coin = (r.get("币种") or "").strip().upper()
        chg = _fnum(r.get("变更"))
        usd = chg if coin in _STABLES else chg * approx_px.get(coin, 0.0)
        if abs(usd) <= 1e-12:
            continue

        ms = monthly.setdefault(ym, _empty_month("binance", ym, "USD"))
        if op == "Deposit":
            ms["deposit"] += abs(usd)
            if abs(usd) >= 10:
                ms["transfer_events"].append({"date": ts[:10], "dir": "in", "usd": round(abs(usd), 2), "coin": coin})
        elif op == "Withdraw":
            ms["withdraw"] += abs(usd)
            if abs(usd) >= 10:
                ms["transfer_events"].append({"date": ts[:10], "dir": "out", "usd": round(abs(usd), 2), "coin": coin})
        elif op == "Realized Profit and Loss":
            ms["realized_pnl"] += usd
        elif op == "Funding Fee":
            ms["funding_fee"] += usd
        elif op in ("Fee", "Transaction Fee"):
            ms["fees"] += abs(usd)
        elif any(k in op for k in ("Interest", "Airdrop", "Reward", "Commission")):
            ms["yield_income"] += max(0.0, usd)

    for ms in monthly.values():
        ms["net_inflow"] = round(ms["deposit"] - ms["withdraw"], 2)
    return {
        "kind": "binance_ledger",
        "account_id": "binance",
        "currency": "USD",
        "monthly": monthly,
        "holdings": [],
        "as_of": "",
    }


def parse_binance_spot(text: str) -> dict:
    reader = csv.DictReader(io.StringIO(text))
    monthly: dict[str, dict] = {}
    for r in reader:
        ts = (r.get("时间") or "").strip()
        if len(ts) < 7:
            continue
        ym = ts[:7]
        amt = _fnum(r.get("金额"))
        ms = monthly.setdefault(ym, _empty_month("binance", ym, "USD"))
        ms["trade_count"] += 1
        ms["trade_volume"] += abs(amt)
        ms["metrics"]["spot_trades"] = ms["metrics"].get("spot_trades", 0) + 1
    return {"kind": "binance_spot", "account_id": "binance", "currency": "USD", "monthly": monthly, "holdings": [], "as_of": ""}


def parse_binance_futures(text: str) -> dict:
    reader = csv.DictReader(io.StringIO(text))
    monthly: dict[str, dict] = {}
    for r in reader:
        ts = (r.get("时间") or "").strip()
        if len(ts) < 7:
            continue
        ym = ts[:7]
        amt = _fnum(r.get("金额"))
        pnl = _fnum(r.get("已实现利润"))
        fee = abs(_fnum(r.get("手续费")))
        ms = monthly.setdefault(ym, _empty_month("binance", ym, "USD"))
        ms["trade_count"] += 1
        ms["trade_volume"] += abs(amt)
        ms["realized_pnl"] += pnl
        ms["fees"] += fee
        ms["metrics"]["futures_trades"] = ms["metrics"].get("futures_trades", 0) + 1
        if abs(pnl) > 1e-9:
            ms["metrics"]["futures_closed_fills"] = ms["metrics"].get("futures_closed_fills", 0) + 1
            if pnl > 0:
                ms["metrics"]["futures_win_fills"] = ms["metrics"].get("futures_win_fills", 0) + 1
    for ms in monthly.values():
        ms["realized_pnl"] = round(ms["realized_pnl"], 2)
        ms["fees"] = round(ms["fees"], 2)
    return {"kind": "binance_futures", "account_id": "binance", "currency": "USD", "monthly": monthly, "holdings": [], "as_of": ""}


# ---------- 4. OKX（统一交易账单 / 资金账单 / 持仓历史 CSV） ----------

def _clean_bom_row(r: dict) -> dict:
    return {
        (k.lstrip("\ufeff") if isinstance(k, str) else k): (v.lstrip("\ufeff") if isinstance(v, str) else v)
        for k, v in r.items()
    }


def parse_okx_unified(text: str) -> dict:
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines[:5]) if "账单类型" in l and "交易账户余额" in l), 0)
    rows = [_clean_bom_row(r) for r in csv.DictReader(io.StringIO("\n".join(lines[start:])))]
    # 按时间正序遍历，维护各币种最新余额（Carry-Forward）以估算每月月末净值
    rows.sort(key=lambda r: r.get("时间", ""))

    monthly: dict[str, dict] = {}
    coin_bal: dict[str, tuple[float, float]] = {}  # ccy -> (qty, usd_val)
    month_snapshots: dict[str, dict[str, tuple[float, float]]] = {}
    last_ts = ""

    for r in rows:
        ts = (r.get("时间") or "").strip()
        if len(ts) < 10:
            continue
        last_ts = max(last_ts, ts)
        ym = ts[:7]
        btype = (r.get("账单类型") or "").strip()
        ttype = (r.get("交易类型") or "").strip()
        pnl_usd = _fnum(r.get("收益-USD"))
        fee_usd = abs(_fnum(r.get("手续费-USD")))
        signed_chg_usd = _fnum(r.get("交易账户余额变动-USD"))
        chg_usd = abs(signed_chg_usd)

        ms = monthly.setdefault(ym, _empty_month("okx", ym, "USD"))
        if ttype in ("资金费收入", "资金费支出"):
            ms["funding_fee"] += pnl_usd
        elif ttype == "强平惩罚费":
            liq_fee = abs(signed_chg_usd) if abs(signed_chg_usd) > 1e-9 else abs(_fnum(r.get("仓位余额变动")))
            ms["fees"] += liq_fee
        elif ttype == "穿仓代偿":
            comp_usd = signed_chg_usd if abs(signed_chg_usd) > 1e-9 else _fnum(r.get("仓位余额变动"))
            ms["realized_pnl"] += comp_usd
        else:
            ms["realized_pnl"] += pnl_usd
        ms["fees"] += fee_usd

        if btype in ("币币", "永续合约") and ttype in ("买入", "卖出", "开多", "平多", "开空", "平空", "强平平多", "强平平空"):
            ms["trade_count"] += 1
            if btype == "币币" and ttype == "买入":
                ms["trade_volume"] += chg_usd
            elif btype == "永续合约":
                ms["trade_volume"] += chg_usd

        ccy = (r.get("交易账户余额单位") or "").strip().upper()
        if ccy:
            qty = _fnum(r.get("交易账户余额"))
            usd = _fnum(r.get("交易账户余额-USD"))
            if qty <= 1e-8 and abs(usd) < 0.01:
                coin_bal.pop(ccy, None)
            else:
                coin_bal[ccy] = (qty, usd)
        month_snapshots[ym] = dict(coin_bal)

    for ym, snap in month_snapshots.items():
        ms = monthly[ym]
        tot_usd = sum(v[1] for v in snap.values())
        stable_usd = sum(v[1] for k, v in snap.items() if k in _STABLES)
        ms["ending_equity"] = round(tot_usd, 2)
        ms["cash_balance"] = round(stable_usd, 2)
        ms["invest_value"] = round(tot_usd - stable_usd, 2)
        ms["breakdown"] = {k: round(v[1], 2) for k, v in sorted(snap.items(), key=lambda kv: -kv[1][1])[:8] if v[1] >= 1.0}

    # 用最终状态构建最新持仓快照
    holdings: list[dict] = []
    as_of = last_ts[:10] if last_ts else ""
    for ccy, (qty, usd) in sorted(coin_bal.items(), key=lambda kv: -kv[1][1]):
        if usd < 1.0:
            continue
        holdings.append({
            "account_id": "okx",
            "as_of": as_of,
            "asset_class": "crypto",
            "symbol": ccy,
            "name": ccy,
            "quantity": round(qty, 8),
            "currency": "USD",
            "price": round(usd / qty, 4) if qty > 0 else None,
            "cost_price": None,
            "market_value": round(usd, 2),
            "unrealized_pnl": None,
            "extra": {},
        })
    return {"kind": "okx_unified", "account_id": "okx", "currency": "USD", "monthly": monthly, "holdings": holdings, "as_of": as_of}


def parse_okx_funding(text: str) -> dict:
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines[:5]) if "转账前余额" in l and "数量-USD" in l), 0)
    monthly: dict[str, dict] = {}
    for raw_r in csv.DictReader(io.StringIO("\n".join(lines[start:]))):
        r = _clean_bom_row(raw_r)
        ts = (r.get("时间") or "").strip()
        if len(ts) < 10:
            continue
        ym = ts[:7]
        typ = (r.get("类型") or "").strip()
        coin = (r.get("币种") or "").strip().upper()
        usd = _fnum(r.get("数量-USD"))
        ms = monthly.setdefault(ym, _empty_month("okx", ym, "USD"))
        if typ == "充币":
            ms["deposit"] += abs(usd)
            if abs(usd) >= 10:
                ms["transfer_events"].append({"date": ts[:10], "dir": "in", "usd": round(abs(usd), 2), "coin": coin})
        elif typ == "提币":
            ms["withdraw"] += abs(usd)
            if abs(usd) >= 10:
                ms["transfer_events"].append({"date": ts[:10], "dir": "out", "usd": round(abs(usd), 2), "coin": coin})
        elif "收益" in typ:
            ms["yield_income"] += max(0.0, usd)
    for ms in monthly.values():
        ms["net_inflow"] = round(ms["deposit"] - ms["withdraw"], 2)
    return {"kind": "okx_funding", "account_id": "okx", "currency": "USD", "monthly": monthly, "holdings": [], "as_of": ""}


def parse_okx_positions(text: str) -> dict:
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines[:5]) if "仓位创建时间" in l), 0)
    monthly: dict[str, dict] = {}
    for raw_r in csv.DictReader(io.StringIO("\n".join(lines[start:]))):
        r = _clean_bom_row(raw_r)
        ts = (r.get("仓位更新时间") or r.get("仓位创建时间") or "").strip()
        if len(ts) < 7:
            continue
        ym = ts[:7]
        pnl = _fnum(r.get("收益额"))
        ctype = (r.get("平仓类型") or "").strip()
        ms = monthly.setdefault(ym, _empty_month("okx", ym, "USD"))
        m = ms["metrics"]
        m["pos_closed"] = m.get("pos_closed", 0) + 1
        if pnl > 0:
            m["pos_wins"] = m.get("pos_wins", 0) + 1
        if "强平" in ctype:
            m["pos_liquidations"] = m.get("pos_liquidations", 0) + 1
    return {"kind": "okx_positions", "account_id": "okx", "currency": "USD", "monthly": monthly, "holdings": [], "as_of": ""}


# ---------- 5. 蚂蚁基金交易明细 PDF ----------

def parse_alipay_fund_pdf(pages: list[pdf_reader.PdfPage]) -> dict:
    """解析蚂蚁（杭州）基金交易明细 PDF（按 6 位基金代码与交易类型精准定位每笔记录）。"""
    # 收集全文档按坐标排布的 (page, x, y, text)，表头各列有固定 x 区间
    # 根据样本（Page 2+）：
    # 订单号(x<90) 交易时间(90..150) 交易类型(150..200) 基金名称(200..265) 基金代码(290..355)
    # 申请金额 申请份额 确认金额 确认份额 手续费 确认日期
    monthly: dict[str, dict] = {}
    fund_state: dict[str, dict] = {}
    last_date = ""

    # 通用做法：把每页所有 span 拼成连续 token，以 32 位订单号切分记录（最稳健，不受跨页/折行影响！）
    all_lines: list[str] = []
    for pg in pages[1:]:
        for ln in pg.text_lines(y_tol=3.0):
            if any(k in ln for k in ("蚂蚁（杭州）基金", "蚂蚁(杭州)基金", "基金交易明细", "订单号 交易时间",
                                     "本《交易明细》", "注:", "1、", "2、", "3、", "4、", "5、")):
                continue
            if re.fullmatch(r"\d+\s*/\s*\d+", ln.strip()):
                continue
            all_lines.append(ln)

    # 通过识别每条记录中的「交易类型 + 6位代码 + 数值串」来切分，比靠订单号跨页更鲁棒
    # 将全文合并为按行文本并抽取所有匹配块
    # 先用坐标按「交易类型」所在行做锚点：
    tx_anchors = ("用户买入", "定投买入", "用户卖出", "强行赎回", "现金分红", "红利再投资", "基金转换")
    records: list[dict] = []

    for pg in pages[1:]:
        # 把本页 span 按 y 分组，找出含交易类型的核心行，同时合并紧邻上下 ±18pt 的折行片段
        lines = pg.lines(y_tol=3.0)
        # 找出表头各列 x 中心，若本页无表头则沿用默认列界
        row_groups: list[list[pdf_reader.Span]] = []
        # 观察发现每条记录包含一个明确的 6 位基金代码（独立 span，如 011102 / 007360 / 100050）
        # 以及同行上的 确认金额、确认份额、手续费
        code_spans = [
            sp for sp in pg.spans
            if re.fullmatch(r"\d{6}", sp.text.strip()) and sp.x > 250
        ]
        code_spans.sort(key=lambda s: -s.y)
        for idx, csp in enumerate(code_spans):
            y_hi = (code_spans[idx - 1].y + csp.y) / 2 if idx > 0 else csp.y + 22
            y_lo = (csp.y + code_spans[idx + 1].y) / 2 if idx + 1 < len(code_spans) else csp.y - 22
            y_hi = min(y_hi, csp.y + 22)
            y_lo = max(y_lo, csp.y - 22)
            band = [sp for sp in pg.spans if y_lo <= sp.y <= y_hi]
            # 同 band 内提取：交易类型、交易时间、基金名（x 在类型和代码之间）、数值列（x > csp.x）
            tx_type = ""
            tx_type_x = 0.0
            for sp in band:
                t = sp.text.strip()
                for anc in tx_anchors:
                    if anc in t:
                        tx_type = anc
                        tx_type_x = sp.x
                        break
                if tx_type:
                    break
            if not tx_type:
                continue

            # 交易时间在订单号右、交易类型左
            date_spans = sorted([sp for sp in band if 75 < sp.x < tx_type_x - 2], key=lambda s: (-s.y, s.x))
            date_str = "".join(sp.text.strip() for sp in date_spans)
            dm = re.search(r"(20\d{2})/(\d{2})/(\d{2})", date_str)
            if not dm:
                continue
            ymd = f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}"
            ym = ymd[:7]
            last_date = max(last_date, ymd)

            # 基金名称在交易类型右、基金代码左
            name_spans = sorted(
                [sp for sp in band if tx_type_x + 15 < sp.x < csp.x - 5],
                key=lambda s: (-s.y, s.x),
            )
            fname = "".join(sp.text.strip() for sp in name_spans if sp.text.strip() != "/")

            # 基金代码右侧依次为：申请金额、申请份额、确认金额、确认份额、手续费、确认日期
            right_spans = sorted([sp for sp in band if sp.x > csp.x + 10], key=lambda s: s.x)
            # 过滤掉确认日期（含 '/' 且像 2026/）
            num_vals: list[float] = []
            for sp in right_spans:
                t = sp.text.strip()
                if re.fullmatch(r"[\d,]+\.\d{2}", t):
                    num_vals.append(_fnum(t))
            # 买入行：[申请金额, 确认金额, 确认份额, 手续费] (4个小数，因申请份额为'/')
            # 卖出行：[申请金额(0.00), 申请份额, 确认金额, 确认份额, 手续费] (5个小数)
            if len(num_vals) < 3:
                continue
            if len(num_vals) >= 5:
                conf_amt, conf_shares, fee = num_vals[2], num_vals[3], num_vals[4]
            elif len(num_vals) == 4:
                conf_amt, conf_shares, fee = num_vals[1], num_vals[2], num_vals[3]
            else:
                conf_amt, conf_shares, fee = num_vals[0], num_vals[1], num_vals[2]

            code = csp.text.strip()
            records.append({
                "ymd": ymd, "ym": ym, "tx_type": tx_type, "code": code,
                "name": fname or code, "amount": conf_amt, "shares": conf_shares, "fee": fee,
            })

    for rec in records:
        ym = rec["ym"]
        ms = monthly.setdefault(ym, _empty_month("alipay_fund", ym, "CNY"))
        ms["trade_count"] += 1
        ms["trade_volume"] += rec["amount"]
        ms["fees"] += rec["fee"]

        fs = fund_state.setdefault(rec["code"], {
            "code": rec["code"], "name": rec["name"],
            "bought_amt": 0.0, "sold_amt": 0.0, "shares": 0.0,
        })
        if len(rec["name"]) > len(fs["name"]):
            fs["name"] = rec["name"]

        if "买入" in rec["tx_type"]:
            ms["deposit"] += rec["amount"]
            fs["bought_amt"] += rec["amount"]
            fs["shares"] += rec["shares"]
        elif "卖出" in rec["tx_type"] or "赎回" in rec["tx_type"]:
            ms["withdraw"] += rec["amount"]
            fs["sold_amt"] += rec["amount"]
            fs["shares"] -= rec["shares"]
        elif "红利再投" in rec["tx_type"]:
            ms["yield_income"] += rec["amount"]
            fs["shares"] += rec["shares"]
        elif "分红" in rec["tx_type"]:
            ms["yield_income"] += rec["amount"]

    for ms in monthly.values():
        ms["net_inflow"] = round(ms["deposit"] - ms["withdraw"], 2)

    # 汇总仍在持有的基金作为持仓参考（仅按剩余份额判断，已全部赎回的基金不将已实现亏损计作资产）
    holdings: list[dict] = []
    for code, fs in sorted(fund_state.items(), key=lambda kv: -(kv[1]["bought_amt"] - kv[1]["sold_amt"])):
        if fs["shares"] <= 0.01:
            continue
        net_cost = round(fs["bought_amt"] - fs["sold_amt"], 2)
        holdings.append({
            "account_id": "alipay_fund",
            "as_of": last_date or "2026-12-31",
            "asset_class": "fund",
            "symbol": code,
            "name": fs["name"],
            "quantity": round(max(0.0, fs["shares"]), 2),
            "currency": "CNY",
            "price": None,
            "cost_price": None,
            "market_value": round(max(0.0, net_cost), 2),
            "unrealized_pnl": None,
            "extra": {"basis": "累计净投入", "bought": round(fs["bought_amt"], 2), "sold": round(fs["sold_amt"], 2)},
        })

    return {"kind": "alipay_fund", "account_id": "alipay_fund", "currency": "CNY", "monthly": monthly, "holdings": holdings, "as_of": last_date}


# ---------- 5b. 蚂蚁基金资产证明 PDF (CNY) ----------

def parse_alipay_fund_asset_pdf(pages: list[pdf_reader.PdfPage]) -> dict:
    """解析蚂蚁（杭州）基金《基金资产证明》PDF，获取精确持仓份额、净值与总资产。"""
    full_text = "\n".join(pg.text() for pg in pages)
    m_dt = re.search(r"截止至\s*(\d{4}-\d{2}-\d{2})", full_text)
    cutoff = m_dt.group(1) if m_dt else ""
    m_tot = re.search(r"合计约为\s*([\d,]+\.\d{2})\s*元", full_text)
    stated_total = _fnum(m_tot.group(1)) if m_tot else 0.0

    holdings: list[dict] = []
    nav_dates: list[str] = []

    for pg in pages:
        spans = pg.spans
        # 6 位基金代码位于 x ∈ [240, 310]
        code_spans = [
            sp for sp in spans
            if 240 <= sp.x <= 310 and re.fullmatch(r"\d{6}", sp.text.strip())
        ]
        for csp in sorted(code_spans, key=lambda s: -s.y):
            code = csp.text.strip()
            band = [sp for sp in spans if abs(sp.y - csp.y) <= 8.5]
            name_spans = sorted(
                [sp for sp in band if 150 <= sp.x < csp.x - 4 and not re.fullmatch(r"\d{10,}", sp.text.strip())],
                key=lambda s: (-round(s.y, 1), s.x),
            )
            fname = "".join(sp.text.strip() for sp in name_spans).strip()
            right_spans = sorted([sp for sp in band if sp.x > csp.x + 8], key=lambda s: s.x)
            # 右侧依次：总份额、单位净值、单位净值日期(YYYYMMDD)、资产小计
            nums = []
            nav_d = ""
            for sp in right_spans:
                t = sp.text.strip()
                if re.fullmatch(r"20\d{6}", t):
                    nav_d = f"{t[:4]}-{t[4:6]}-{t[6:8]}"
                    nav_dates.append(nav_d)
                elif re.fullmatch(r"[\d,]+\.\d+", t):
                    nums.append(_fnum(t))
            if len(nums) < 3:
                continue
            shares, nav, mv = nums[0], nums[1], nums[-1]
            holdings.append({
                "account_id": "alipay_fund",
                "as_of": nav_d or cutoff or "2026-12-31",
                "asset_class": "fund",
                "symbol": code,
                "name": fname or code,
                "quantity": round(shares, 2),
                "currency": "CNY",
                "price": round(nav, 4),
                "cost_price": None,
                "market_value": round(mv, 2),
                "unrealized_pnl": None,
                "extra": {"basis": "资产证明", "nav_date": nav_d, "cutoff": cutoff},
            })

    holdings.sort(key=lambda h: -h["market_value"])
    calc_total = round(sum(h["market_value"] for h in holdings), 2)
    total = round(stated_total or calc_total, 2)
    as_of = max(nav_dates) if nav_dates else cutoff
    # 同一份资产证明的所有持仓统一归属同一快照日期（QDII 基金净值日 T-1 保留在 extra.nav_date）
    if as_of:
        for h in holdings:
            h["as_of"] = as_of
    if as_of and len(as_of) >= 7:
        ym = as_of[:7]
    elif cutoff and cutoff.endswith("-01-01"):
        ym = f"{int(cutoff[:4]) - 1}-12"
    elif cutoff:
        ym = cutoff[:7]
    else:
        ym = "2026-12"

    monthly = {}
    if total > 0:
        ms = _empty_month("alipay_fund", ym, "CNY")
        ms["ending_equity"] = total
        ms["cash_balance"] = 0.0
        ms["invest_value"] = total
        ms["breakdown"] = {"基金持仓": total}
        ms["metrics"] = {"source": "资产证明", "as_of": as_of or cutoff}
        monthly[ym] = ms

    return {
        "kind": "alipay_fund_asset",
        "account_id": "alipay_fund",
        "currency": "CNY",
        "monthly": monthly,
        "holdings": holdings,
        "as_of": as_of or cutoff,
    }


# ---------- 多文件合并与跨所互转识别 ----------

def merge_trading_batch(items: list[dict]) -> dict:
    """将同一批次中解析出的多份交易账户文件合并为按 (account_id, month) 聚合结果及按 (account_id, as_of) 保留的持仓快照。"""
    unique_items: list[dict] = []
    seen_item_sigs: set[str] = set()
    for it in items:
        sig = json.dumps(
            {
                "account_id": it.get("account_id"),
                "kind": it.get("kind") or "_default",
                "as_of": it.get("as_of") or "",
                "monthly": it.get("monthly") or {},
                "holdings": it.get("holdings") or [],
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        if sig in seen_item_sigs:
            continue
        seen_item_sigs.add(sig)
        unique_items.append(it)

    # 若同月同时存在 binance_ledger 与 binance_futures，以 binance_ledger 的盈亏与手续费为准避免重复累加
    binance_ledger_months: set[str] = set()
    for it in unique_items:
        if it.get("account_id") == "binance" and it.get("kind") == "binance_ledger":
            binance_ledger_months.update((it.get("monthly") or {}).keys())

    by_acct_month: dict[tuple[str, str], dict] = {}
    val_asof: dict[tuple[str, str], dict[str, str]] = {}
    holdings_by_key: dict[tuple[str, str], list[dict]] = {}

    for it in unique_items:
        aid = it["account_id"]
        ccy = it["currency"]
        src_kind = it.get("kind") or ""
        item_asof = str(it.get("as_of") or "")

        for ym, ms in it.get("monthly", {}).items():
            key = (aid, ym)
            if key not in by_acct_month:
                by_acct_month[key] = _empty_month(aid, ym, ccy)
                val_asof[key] = {}
            dst = by_acct_month[key]
            asof_map = val_asof[key]
            snap_asof = item_asof or str((ms.get("metrics") or {}).get("as_of") or "")

            dst["deposit"] += float(ms.get("deposit", 0.0) or 0.0)
            dst["withdraw"] += float(ms.get("withdraw", 0.0) or 0.0)
            if not (aid == "binance" and src_kind == "binance_futures" and ym in binance_ledger_months):
                dst["realized_pnl"] += float(ms.get("realized_pnl", 0.0) or 0.0)
                dst["fees"] += float(ms.get("fees", 0.0) or 0.0)
            dst["yield_income"] += float(ms.get("yield_income", 0.0) or 0.0)
            dst["funding_fee"] += float(ms.get("funding_fee", 0.0) or 0.0)
            dst["trade_count"] += int(ms.get("trade_count", 0) or 0)
            dst["trade_volume"] += float(ms.get("trade_volume", 0.0) or 0.0)

            for vk in ("cash_balance", "invest_value", "ending_equity"):
                if ms.get(vk) is not None:
                    prev_d = asof_map.get(vk, "")
                    if dst[vk] is None or not prev_d or snap_asof >= prev_d:
                        dst[vk] = round(float(ms[vk]), 2)
                        if snap_asof:
                            asof_map[vk] = snap_asof

            if ms.get("breakdown"):
                prev_bd = asof_map.get("breakdown", "")
                if not dst["breakdown"] or not prev_bd or snap_asof >= prev_bd:
                    dst["breakdown"].update(ms["breakdown"])
                    if snap_asof:
                        asof_map["breakdown"] = snap_asof

            for mk, mv in (ms.get("metrics") or {}).items():
                if isinstance(mv, (int, float)) and mk in dst["metrics"] and isinstance(dst["metrics"][mk], (int, float)):
                    dst["metrics"][mk] += mv
                else:
                    dst["metrics"][mk] = mv

            dst["transfer_events"].extend(ms.get("transfer_events", []))

        # 按 (account_id, as_of) 保留每一个历史日期的持仓快照，不丢弃较早月份
        hlist = it.get("holdings") or []
        if hlist:
            by_date: dict[str, list[dict]] = defaultdict(list)
            for h in hlist:
                d_key = h.get("as_of") or item_asof
                by_date[d_key].append(h)
            for d_key, sub_list in by_date.items():
                holdings_by_key[(aid, d_key)] = sub_list

    for (aid, _), dst in by_acct_month.items():
        dst["deposit"] = round(dst["deposit"], 2)
        dst["withdraw"] = round(dst["withdraw"], 2)
        dst["net_inflow"] = round(dst["deposit"] - dst["withdraw"], 2)
        dst["realized_pnl"] = round(dst["realized_pnl"], 2)
        dst["yield_income"] = round(dst["yield_income"], 2)
        dst["fees"] = round(dst["fees"], 2)
        dst["funding_fee"] = round(dst["funding_fee"], 2)
        dst["trade_volume"] = round(dst["trade_volume"], 2)
        if aid == "zabank" and dst["ending_equity"] is None:
            if dst["cash_balance"] is not None or dst["invest_value"] is not None:
                dst["ending_equity"] = round((dst["cash_balance"] or 0.0) + (dst["invest_value"] or 0.0), 2)

    # 识别 Binance ↔ OKX 跨交易所内部互转（48 小时内、金额差 <= 2% 的提币与充币配对）
    _detect_crypto_internal_transfers(by_acct_month)

    monthly_list = []
    for key in sorted(by_acct_month.keys()):
        row = dict(by_acct_month[key])
        row.pop("transfer_events", None)
        monthly_list.append(row)

    holdings_list = []
    for key in sorted(holdings_by_key.keys()):
        holdings_list.extend(holdings_by_key[key])

    return {"monthly": monthly_list, "holdings": holdings_list}


def _detect_crypto_internal_transfers(by_acct_month: dict[tuple[str, str], dict]):
    events = []
    for (aid, ym), row in by_acct_month.items():
        if aid not in ("binance", "okx"):
            continue
        for ev in row.get("transfer_events", []):
            events.append({"aid": aid, "ym": ym, **ev, "used": False})

    outs = [e for e in events if e["dir"] == "out"]
    ins = [e for e in events if e["dir"] == "in"]

    for o in outs:
        od = datetime.strptime(o["date"], "%Y-%m-%d")
        best = None
        best_diff = 1e9
        for i in ins:
            if i["used"] or i["aid"] == o["aid"]:
                continue
            id_ = datetime.strptime(i["date"], "%Y-%m-%d")
            ddays = abs((id_ - od).days)
            if ddays > 2:
                continue
            ratio = abs(i["usd"] - o["usd"]) / max(i["usd"], o["usd"], 1.0)
            if ratio <= 0.02 and ratio < best_diff:
                best = i
                best_diff = ratio
        if best is not None:
            o["used"] = True
            best["used"] = True
            amt = round(min(o["usd"], best["usd"]), 2)
            # 在出金方与入金方的 metrics 中记录跨所内部互转额，汇总总净入金与桑基图时自动抵消
            om = by_acct_month[(o["aid"], o["ym"])]["metrics"]
            im = by_acct_month[(best["aid"], best["ym"])]["metrics"]
            om["internal_out_usd"] = round(om.get("internal_out_usd", 0.0) + amt, 2)
            im["internal_in_usd"] = round(im.get("internal_in_usd", 0.0) + amt, 2)
