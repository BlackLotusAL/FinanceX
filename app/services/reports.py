"""年度收支总览图表数据、年度利润表与全量流水 CSV 导出。"""
import csv
import io
from collections import defaultdict
from datetime import date as Date

from ..storage import db
from . import ledger, parsers, trading


def years(conn):
    ys = {r[0] for r in conn.execute("SELECT DISTINCT substr(date, 1, 4) FROM flows")}
    ys.add(str(Date.today().year))
    return sorted(ys, reverse=True)


def latest_flow_year(conn) -> str:
    r = conn.execute("SELECT MAX(substr(date, 1, 4)) FROM flows").fetchone()
    return r[0] if (r and r[0]) else str(Date.today().year)


def latest_flow_month(conn) -> str:
    r = conn.execute("SELECT MAX(substr(date, 1, 7)) FROM flows").fetchone()
    return r[0] if (r and r[0]) else Date.today().strftime("%Y-%m")


def overview_data(conn, year: str | None = None):
    ys = years(conn)
    y = year or latest_flow_year(conn)
    flows = db.rows(conn.execute(
        "SELECT f.*, c.grp, c.name AS cat_name FROM flows f "
        "LEFT JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 4)=?",
        (y,),
    ))
    by_month = defaultdict(list)
    consume_by_cat = defaultdict(float)
    cat_names = {}
    for f in flows:
        if f["type"] not in ("income", "expense"):
            continue
        m = int(f["date"][5:7])
        by_month[m].append(f)
        if f["type"] == "expense" and f.get("grp") != "deduct":
            key = f["category_id"] if f["category_id"] else 0
            consume_by_cat[key] += f["amount"]
            cat_names[key] = f["cat_name"] or "未分类"

    monthly = []
    for m in range(1, 13):
        m_flows = by_month[m]
        s = ledger.summarize(m_flows)
        monthly.append({
            "month": f"{y}-{m:02d}",
            "m": m,
            "has_data": len(m_flows) > 0,
            **s,
        })

    pos_consume = sum(v for v in consume_by_cat.values() if v > 0)
    breakdown = []
    for cid, amt in sorted(consume_by_cat.items(), key=lambda kv: kv[1], reverse=True):
        if abs(amt) < 0.005:
            continue
        breakdown.append({
            "category_id": cid or None,
            "name": cat_names[cid],
            "amount": round(amt, 2),
            "share": (amt / pos_consume) if (amt > 0 and pos_consume > 0) else 0.0,
        })

    # 最近 12 个自然月（以最新有流水的月份为终点，跨年连续）
    anchor = latest_flow_month(conn)
    start_m = ledger.month_add(anchor, -11)
    r12_flows = db.rows(conn.execute(
        "SELECT f.*, c.grp FROM flows f LEFT JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 7) BETWEEN ? AND ?",
        (start_m, anchor),
    ))
    r12_map = defaultdict(list)
    for f in r12_flows:
        r12_map[f["date"][:7]].append(f)

    recent_12 = []
    cur = start_m
    for _ in range(12):
        mf = r12_map[cur]
        s = ledger.summarize(mf)
        recent_12.append({"month": cur, "has_data": len(mf) > 0, **s})
        cur = ledger.month_add(cur, 1)

    return {
        "empty": conn.execute("SELECT COUNT(*) FROM flows").fetchone()[0] == 0,
        "year": y,
        "years": ys,
        "latest_month": anchor,
        "total": ledger.summarize(flows),
        "monthly": monthly,
        "consume_breakdown": breakdown,
        "recent_12": recent_12,
    }


def income_statement(conn, year: str | None = None):
    is_years = sorted(set(years(conn)) | set(trading.trading_years(conn)), reverse=True)
    if year:
        y = year
    else:
        r_f = conn.execute("SELECT MAX(substr(date, 1, 4)) FROM flows").fetchone()
        r_t = conn.execute("SELECT MAX(substr(month, 1, 4)) FROM trading_monthly").fetchone()
        cands = [x[0] for x in (r_f, r_t) if x and x[0]]
        y = max(cands) if cands else str(Date.today().year)
    last_row = conn.execute(
        "SELECT MAX(substr(date, 6, 2)) FROM flows WHERE substr(date, 1, 4)=?", (y,)
    ).fetchone()
    last_flow = int(last_row[0] or 0)

    flows = db.rows(conn.execute(
        "SELECT f.*, c.grp, c.name AS cat_name FROM flows f LEFT JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 4)=?",
        (y,),
    ))
    cells = defaultdict(lambda: [0.0] * 12)
    uncat_income = [0.0] * 12
    uncat_expense = [0.0] * 12
    by_month = defaultdict(list)
    consume_by_cat = defaultdict(float)
    cat_names = {}

    for f in flows:
        if f["type"] not in ("income", "expense"):
            continue
        m = int(f["date"][5:7])
        by_month[m].append(f)
        if f["category_id"]:
            cells[f["category_id"]][m - 1] += f["amount"]
        elif f["type"] == "income":
            uncat_income[m - 1] += f["amount"]
        else:
            uncat_expense[m - 1] += f["amount"]
        if f["type"] == "expense" and f.get("grp") != "deduct":
            key = f["category_id"] if f["category_id"] else 0
            consume_by_cat[key] += f["amount"]
            cat_names[key] = f["cat_name"] or "未分类"

    # 方案 A：汇总交易账户已实现盈亏 + 利息分红 + 资金费（按实时汇率折算人民币）+ 流水中的已实现投资损益
    rates = trading.get_fx_rates(conn)
    trading_realized = [0.0] * 12
    for tr in db.rows(conn.execute(
        "SELECT month, currency, realized_pnl, yield_income, funding_fee "
        "FROM trading_monthly WHERE substr(month, 1, 4)=?",
        (y,),
    )):
        tr_ret = (
            float(tr["realized_pnl"] or 0.0)
            + float(tr["yield_income"] or 0.0)
            + float(tr["funding_fee"] or 0.0)
        )
        if abs(tr_ret) >= 0.005:
            tm = int(tr["month"][5:7])
            trading_realized[tm - 1] += trading.to_cny(tr_ret, tr["currency"], rates)

    last_tr = max((i + 1 for i, v in enumerate(trading_realized) if abs(v) >= 0.005), default=0)
    last = max(last_flow, last_tr)
    months = list(range(1, last + 1))

    summary = {}
    monthly = []
    realized_flows = [0.0] * 12
    realized_total = [0.0] * 12
    comprehensive = {}
    for m in range(1, 13):
        mf = by_month[m]
        s = ledger.summarize(mf)
        rf = s["realized_pnl"]
        rt = round(trading_realized[m - 1], 2)
        rtot = round(rf + rt, 2)
        realized_flows[m - 1] = rf
        realized_total[m - 1] = rtot
        comp = round(s["balance"] + rtot, 2)
        s["realized_trading"] = rt
        s["realized_total"] = rtot
        s["comprehensive_net"] = comp
        if m in months:
            summary[m] = s
            comprehensive[m] = comp
        monthly.append({"month": f"{y}-{m:02d}", "m": m, "has_data": len(mf) > 0 or abs(rt) >= 0.005, **s})

    total = ledger.summarize(flows)
    total_rt = round(sum(trading_realized), 2)
    total_realized = round(total["realized_pnl"] + total_rt, 2)
    total["realized_trading"] = total_rt
    total["realized_total"] = total_realized
    total["comprehensive_net"] = round(total["balance"] + total_realized, 2)

    pos_consume = sum(v for v in consume_by_cat.values() if v > 0)
    consume_breakdown = [
        {
            "category_id": cid or None,
            "name": cat_names[cid],
            "amount": round(amt, 2),
            "share": (amt / pos_consume) if (amt > 0 and pos_consume > 0) else 0.0,
        }
        for cid, amt in sorted(consume_by_cat.items(), key=lambda kv: kv[1], reverse=True)
        if abs(amt) >= 0.005
    ]

    anchor = latest_flow_month(conn)
    start_m = ledger.month_add(anchor, -11)
    r12_flows = db.rows(conn.execute(
        "SELECT f.*, c.grp FROM flows f LEFT JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 7) BETWEEN ? AND ?",
        (start_m, anchor),
    ))
    r12_map = defaultdict(list)
    for f in r12_flows:
        r12_map[f["date"][:7]].append(f)
    recent_12 = []
    cur = start_m
    for _ in range(12):
        mf = r12_map[cur]
        s = ledger.summarize(mf)
        recent_12.append({"month": cur, "has_data": len(mf) > 0, **s})
        cur = ledger.month_add(cur, 1)

    return {
        "year": y,
        "months": months,
        "categories": ledger.categories(conn),
        "cells": {k: [round(x, 2) for x in v] for k, v in cells.items()},
        "uncat": {
            "income": [round(x, 2) for x in uncat_income],
            "expense": [round(x, 2) for x in uncat_expense],
        },
        "realized": {
            "flows": [round(x, 2) for x in realized_flows],
            "trading": [round(x, 2) for x in trading_realized],
            "total": [round(x, 2) for x in realized_total],
        },
        "comprehensive": comprehensive,
        "summary": summary,
        "total": total,
        "monthly": monthly,
        "consume_breakdown": consume_breakdown,
        "recent_12": recent_12,
        "years": is_years,
    }


def export_csv(conn) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["日期", "类型", "性质组", "分类", "金额", "来源", "商户", "商品说明", "订单号", "标签"])
    type_names = {"income": "收入", "expense": "支出"}
    for f in conn.execute(
        "SELECT f.*, c.grp, c.name AS cat FROM flows f "
        "LEFT JOIN categories c ON c.id = f.category_id "
        "ORDER BY f.date, f.id"
    ):
        grp_lbl = db.GRP_LABELS.get(f["grp"], "") if f["grp"] else "未分类"
        w.writerow([
            f["date"],
            type_names.get(f["type"], f["type"]),
            grp_lbl,
            f["cat"] or "未分类",
            f"{f['amount']:.2f}",
            parsers.SOURCE_NAMES.get(f["source"], f["source"]),
            f["merchant"],
            f["description"],
            f["order_no"] or "",
            f["tag"],
        ])
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def export_income_statement_csv(conn, year: str | None = None) -> tuple[bytes, str]:
    """导出指定年份的年度利润表按月矩阵 CSV（UTF-8 BOM，Excel 直接打开无乱码）。"""
    d = income_statement(conn, year)
    y = d["year"]
    ms = d["months"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["科目", *[f"{m}月" for m in ms], f"1-{ms[-1]}月合计" if ms else "合计"])

    def fmt_v(v):
        return "" if abs(v) < 0.005 else f"{v:.2f}"

    def write_row(label, vals, total_val=None):
        tot = sum(vals) if total_val is None else total_val
        w.writerow([label, *[fmt_v(v) for v in vals], fmt_v(tot)])

    cats = d["categories"]
    vals_of = lambda cid: [(d["cells"].get(cid) or [0.0] * 12)[m - 1] for m in ms]
    has_any = lambda arr: any(abs(v) > 0.004 for v in arr)

    write_row("经常性收入", [d["summary"][m]["income"] for m in ms], d["total"]["income"])
    for grp in ("salary", "invest"):
        for c in [x for x in cats if x["grp"] == grp]:
            vs = vals_of(c["id"])
            if has_any(vs):
                write_row(f"  {c['name']}", vs)
    u_inc = [d["uncat"]["income"][m - 1] for m in ms]
    if has_any(u_inc):
        write_row("  未分类收入", u_inc)

    write_row("支出", [d["summary"][m]["expense"] for m in ms], d["total"]["expense"])
    ded_vs = [d["summary"][m]["deduct"] for m in ms]
    if has_any(ded_vs):
        write_row("  工资减扣", ded_vs, d["total"]["deduct"])
        for c in [x for x in cats if x["grp"] == "deduct"]:
            vs = vals_of(c["id"])
            if has_any(vs):
                write_row(f"    {c['name']}", vs)
    write_row("  消费支出", [d["summary"][m]["consume"] for m in ms], d["total"]["consume"])
    for c in [x for x in cats if x["grp"] == "consume"]:
        vs = vals_of(c["id"])
        if has_any(vs):
            write_row(f"    {c['name']}", vs)
    u_exp = [d["uncat"]["expense"][m - 1] for m in ms]
    if has_any(u_exp):
        write_row("    未分类支出", u_exp)

    write_row("经营结余", [d["summary"][m]["balance"] for m in ms], d["total"]["balance"])
    w.writerow([
        "储蓄率（税后）",
        *["" if d["summary"][m]["rate"] is None else f"{d['summary'][m]['rate'] * 100:.1f}%" for m in ms],
        "" if d["total"]["rate"] is None else f"{d['total']['rate'] * 100:.1f}%",
    ])
    r_vs = [d["realized"]["total"][m - 1] for m in ms]
    if has_any(r_vs) or abs(d["total"]["realized_total"]) >= 0.005:
        write_row("已实现投资损益", r_vs, d["total"]["realized_total"])
        write_row(
            "综合净利润",
            [d["summary"][m]["comprehensive_net"] for m in ms],
            d["total"]["comprehensive_net"],
        )
    return ("\ufeff" + out.getvalue()).encode("utf-8"), y


def sankey_data(conn, month: str | None = None, year: str | None = None) -> dict:
    """构建月度（或全年）收入流向桑基图数据（4 列严格流量守恒 DAG）。

    Layer 0: 资金来源（各收入分类；若支出+净投入大于收入，补「动用存量资金」节点）
    Layer 1: 资金池中枢（当月总收入 / 当期可用资金）
    Layer 2: 一级去向（工资减扣、消费支出、净储蓄与投资）
    Layer 3: 二级细项（社保/公积金/个税、Top 消费分类、各交易账户净入金、现金留存）
    """
    if month:
        y = month[:4]
        flows = db.rows(conn.execute(
            "SELECT f.*, c.grp, c.name AS cat_name FROM flows f "
            "LEFT JOIN categories c ON c.id = f.category_id "
            "WHERE substr(f.date, 1, 7)=?",
            (month,),
        ))
        tr_inflows = trading.period_net_inflows_cny(conn, month=month)
        scope_label = f"{int(month[:4])} 年 {int(month[5:7])} 月"
        bill_prefix = f"#/bills/{month}"
    else:
        y = year or latest_flow_year(conn)
        flows = db.rows(conn.execute(
            "SELECT f.*, c.grp, c.name AS cat_name FROM flows f "
            "LEFT JOIN categories c ON c.id = f.category_id "
            "WHERE substr(f.date, 1, 4)=?",
            (y,),
        ))
        tr_inflows = trading.period_net_inflows_cny(conn, year=y)
        scope_label = f"{y} 年全年"
        bill_prefix = f"#/is?year={y}"

    # 可选月份列表（当年全部有流水月份）
    avail_months = [
        r[0] for r in conn.execute(
            "SELECT DISTINCT substr(date,1,7) FROM flows WHERE substr(date,1,4)=? ORDER BY 1",
            (y,),
        )
    ]

    # 按分类汇总收入、工资减扣、消费支出
    inc_by_cat = defaultdict(float)
    ded_by_cat = defaultdict(float)
    con_by_cat = defaultdict(float)
    cat_meta = {}

    for f in flows:
        if f["type"] not in ("income", "expense"):
            continue
        cid = f["category_id"] or 0
        cname = f["cat_name"] or ("未分类收入" if f["type"] == "income" else "未分类支出")
        cat_meta[(f["type"], cid)] = cname
        if f["type"] == "income":
            if f.get("grp") == "realized":
                continue
            inc_by_cat[cid] += f["amount"]
        elif f.get("grp") == "deduct":
            ded_by_cat[cid] += f["amount"]
        else:
            con_by_cat[cid] += f["amount"]

    inc_items = [(cid, round(v, 2)) for cid, v in inc_by_cat.items() if v > 0.01]
    inc_items.sort(key=lambda x: -x[1])
    inc_neg_items = [(cid, cat_meta[("income", cid)], round(-v, 2)) for cid, v in inc_by_cat.items() if v < -0.01]
    inc_neg_items.sort(key=lambda x: -x[2])
    inc_adj_out = round(sum(val for _, _, val in inc_neg_items), 2)

    ded_items = [(cid, round(v, 2)) for cid, v in ded_by_cat.items() if v > 0.01]
    ded_items.sort(key=lambda x: -x[1])
    con_items_raw = [(cid, round(v, 2)) for cid, v in con_by_cat.items() if v > 0.01]
    con_items_raw.sort(key=lambda x: -x[1])

    # 净退款分类（如当期某分类退款大于消费）：作为资金流入项计入桑基图守恒，同时在净消费汇总中冲减
    ded_refund_items = [(cid, cat_meta[("expense", cid)], round(-v, 2)) for cid, v in ded_by_cat.items() if v < -0.01]
    con_refund_items = [(cid, cat_meta[("expense", cid)], round(-v, 2)) for cid, v in con_by_cat.items() if v < -0.01]
    refund_items = sorted(ded_refund_items + con_refund_items, key=lambda x: -x[2])
    ded_refund_in = round(sum(val for _, _, val in ded_refund_items), 2)
    con_refund_in = round(sum(val for _, _, val in con_refund_items), 2)
    total_refund_in = round(ded_refund_in + con_refund_in, 2)

    # 消费分类保留 Top 6，小项合并进「其余消费」以保持桑基图整洁
    con_items = []
    other_con = 0.0
    for idx, (cid, val) in enumerate(con_items_raw):
        if idx < 6:
            con_items.append((cid, cat_meta[("expense", cid)], val))
        else:
            other_con += val
    if other_con > 0.01:
        con_items.append((None, "其余消费", round(other_con, 2)))

    gross_income = round(sum(v for _, v in inc_items), 2)
    total_income = round(gross_income - inc_adj_out, 2)
    gross_deduct = round(sum(v for _, v in ded_items), 2)
    gross_consume = round(sum(v for _, _, v in con_items), 2)
    total_deduct = round(gross_deduct - ded_refund_in, 2)
    total_consume = round(gross_consume - con_refund_in, 2)
    total_expense = round(total_deduct + total_consume, 2)
    balance = round(total_income - total_expense, 2)

    # 交易账户正向净入金（流向投资账户）
    pos_tr = [t for t in tr_inflows if t["net_inflow_cny"] > 0.01]
    neg_tr = [t for t in tr_inflows if t["net_inflow_cny"] < -0.01]
    total_tr_in = round(sum(t["net_inflow_cny"] for t in pos_tr), 2)
    total_tr_out = round(sum(-t["net_inflow_cny"] for t in neg_tr), 2)

    # 流量守恒计算：
    # 可用流入 = 正向收入 + 净退款返还；去向需求 = 正向工资减扣 + 正向日常消费 + 收入冲减 + 流入交易账户
    # 若去向需求 > 可用流入，优先由交易账户净回流补足，剩余由「动用存量资金」补足
    total_available = round(gross_income + total_refund_in, 2)
    total_need = round(gross_deduct + gross_consume + inc_adj_out + total_tr_in, 2)
    cash_retained = round(max(0.0, total_available - total_need), 2)
    shortfall = round(max(0.0, total_need - total_available), 2)

    tr_backflow_used = round(min(shortfall, total_tr_out), 2)
    from_savings = round(max(0.0, shortfall - tr_backflow_used), 2)
    hub_total = round(total_available + tr_backflow_used + from_savings, 2)

    if hub_total < 0.01:
        return {
            "empty": True,
            "month": month,
            "year": y,
            "label": scope_label,
            "months": avail_months,
            "fx_rates": trading.get_fx_rates(conn),
            "nodes": [],
            "links": [],
            "summary": {
                "income": 0.0, "expense": 0.0, "deduct": 0.0, "consume": 0.0,
                "balance": 0.0, "trading_inflow": 0.0, "cash_retained": 0.0, "from_savings": 0.0,
            },
        }

    nodes = []
    links = []

    def add_node(nid, label, col, value, role, href=""):
        nodes.append({
            "id": nid,
            "label": label,
            "col": col,
            "value": round(value, 2),
            "pct": round(value / hub_total, 4) if hub_total > 0 else 0.0,
            "role": role,
            "href": href,
        })

    def add_link(src, dst, value, role):
        if value > 0.01:
            links.append({"source": src, "target": dst, "value": round(value, 2), "role": role})

    def bill_href(query: str) -> str:
        return f"{bill_prefix}?{query}" if month else bill_prefix

    # Layer 0: 来源
    for cid, val in inc_items:
        nid = f"inc_{cid}"
        href = bill_href(f"cat={cid}" if cid else "uncategorized=1&utype=income")
        add_node(nid, cat_meta[("income", cid)], 0, val, "income", href)
        add_link(nid, "hub", val, "income")
    for idx, (cid, cname, val) in enumerate(refund_items):
        nid = f"ref_{cid if cid else f'uncat_{idx}'}"
        href = bill_href(f"cat={cid}" if cid else "uncategorized=1&utype=expense")
        add_node(nid, f"{cname}退款", 0, val, "income", href)
        add_link(nid, "hub", val, "income")
    if tr_backflow_used > 0.01:
        add_node("src_tr_back", "交易账户回流", 0, tr_backflow_used, "invest", "#/trading")
        add_link("src_tr_back", "hub", tr_backflow_used, "invest")
    if from_savings > 0.01:
        add_node("src_savings", "动用存量资金", 0, from_savings, "deficit", "")
        add_link("src_savings", "hub", from_savings, "deficit")

    # Layer 1: 中枢
    hub_lbl = "当期总收入" if (from_savings < 0.01 and tr_backflow_used < 0.01 and total_refund_in < 0.01) else "当期可用资金"
    add_node("hub", hub_lbl, 1, hub_total, "hub", bill_prefix)

    # Layer 2 & 3: 一级与二级去向
    if inc_adj_out > 0.01:
        add_node("grp_inc_adj", "收入冲减", 2, inc_adj_out, "deduct", bill_href("type=income"))
        add_link("hub", "grp_inc_adj", inc_adj_out, "deduct")
        for idx, (cid, cname, val) in enumerate(inc_neg_items):
            nid = f"inc_adj_{cid if cid else f'uncat_{idx}'}"
            href = bill_href(f"cat={cid}" if cid else "uncategorized=1&utype=income")
            add_node(nid, f"{cname}冲减", 3, val, "deduct", href)
            add_link("grp_inc_adj", nid, val, "deduct")

    if gross_deduct > 0.01:
        add_node("grp_deduct", "工资减扣", 2, gross_deduct, "deduct", bill_href("grp=deduct"))
        add_link("hub", "grp_deduct", gross_deduct, "deduct")
        for cid, val in ded_items:
            nid = f"ded_{cid}"
            add_node(nid, cat_meta[("expense", cid)], 3, val, "deduct", bill_href(f"cat={cid}"))
            add_link("grp_deduct", nid, val, "deduct")

    if gross_consume > 0.01:
        add_node("grp_consume", "日常消费", 2, gross_consume, "consume", bill_href("grp=consume"))
        add_link("hub", "grp_consume", gross_consume, "consume")
        for idx, (cid, cname, val) in enumerate(con_items):
            nid = f"con_{cid if cid is not None else f'other_{idx}'}"
            href = bill_href(f"cat={cid}" if cid else ("uncategorized=1&utype=expense" if cid == 0 else "grp=consume"))
            add_node(nid, cname, 3, val, "consume", href)
            add_link("grp_consume", nid, val, "consume")

    save_invest_total = round(total_tr_in + cash_retained, 2)
    if save_invest_total > 0.01:
        grp_lbl = "投资与储蓄" if total_tr_in > 0.01 else "净储蓄留存"
        add_node("grp_save", grp_lbl, 2, save_invest_total, "save", "#/trading" if total_tr_in > 0.01 else bill_prefix)
        add_link("hub", "grp_save", save_invest_total, "save")
        for t in pos_tr:
            nid = f"tr_{t['id']}"
            add_node(nid, f"流入 {t['name']}", 3, t["net_inflow_cny"], "invest", "#/trading")
            add_link("grp_save", nid, t["net_inflow_cny"], "invest")
        if cash_retained > 0.01:
            add_node("cash_keep", "现金/存款留存", 3, cash_retained, "save", "")
            add_link("grp_save", "cash_keep", cash_retained, "save")

    return {
        "empty": False,
        "month": month,
        "year": y,
        "label": scope_label,
        "months": avail_months,
        "fx_rates": trading.get_fx_rates(conn),
        "nodes": nodes,
        "links": links,
        "summary": {
            "income": total_income,
            "expense": total_expense,
            "deduct": total_deduct,
            "consume": total_consume,
            "balance": balance,
            "trading_inflow": total_tr_in,
            "trading_backflow": tr_backflow_used,
            "cash_retained": cash_retained,
            "from_savings": from_savings,
            "hub_total": hub_total,
        },
    }
