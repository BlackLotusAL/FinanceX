"""月度流水、扁平分类与核心收支/储蓄率统计。"""
import calendar
from collections import defaultdict
from datetime import date as Date

from ..storage import db

EPS = 1e-9


def month_add(month: str, n: int) -> str:
    y, m = int(month[:4]), int(month[5:7])
    m += n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def month_end(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{month}-{calendar.monthrange(y, m)[1]:02d}"


def clamp_day(day: int, month: str):
    last = int(month_end(month)[8:])
    d = max(1, min(int(day), last))
    return f"{month}-{d:02d}", d != int(day)


def categories(conn):
    return db.rows(conn.execute(
        "SELECT id, grp, name, sort FROM categories "
        "ORDER BY CASE grp WHEN 'salary' THEN 1 WHEN 'invest' THEN 2 WHEN 'deduct' THEN 3 WHEN 'consume' THEN 4 ELSE 5 END, sort, id"
    ))


def validate_flow_category(conn, typ: str, category_id):
    if typ not in ("income", "expense"):
        raise ValueError("类型应为收入或支出")
    if category_id in (None, ""):
        return None
    cid = int(category_id)
    row = conn.execute("SELECT grp FROM categories WHERE id=?", (cid,)).fetchone()
    if not row:
        raise ValueError("分类不存在")
    if db.GRP_TYPE[row["grp"]] != typ:
        raise ValueError("分类与收支类型不一致")
    return cid


def month_flows(conn, month: str):
    return db.rows(conn.execute(
        "SELECT f.*, c.grp, c.name AS cat_name FROM flows f "
        "LEFT JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 7) = ? ORDER BY f.date DESC, f.id DESC",
        (month,),
    ))


def summarize(flows):
    """经常性收入、支出（工资减扣 / 消费支出）、经营结余、税后储蓄率、已实现投资损益。

    方案 A：已实现投资损益（grp='realized'）不计入经常性收入与储蓄率，单独列示并汇总至综合净利润。
    """
    income = sum(f["amount"] for f in flows if f["type"] == "income" and f.get("grp") != "realized")
    realized_pnl = sum(f["amount"] for f in flows if f.get("grp") == "realized")
    expense = sum(f["amount"] for f in flows if f["type"] == "expense")
    deduct = sum(f["amount"] for f in flows if f["type"] == "expense" and f.get("grp") == "deduct")
    has_salary = any(f["type"] == "income" and f.get("grp") == "salary" for f in flows)
    net_income = income - deduct
    balance = income - expense
    rate = (balance / net_income) if (has_salary and net_income > EPS) else None
    return {
        "income": round(income, 2),
        "net_income": round(net_income, 2),
        "expense": round(expense, 2),
        "deduct": round(deduct, 2),
        "consume": round(expense - deduct, 2),
        "balance": round(balance, 2),
        "rate": rate,
        "realized_pnl": round(realized_pnl, 2),
        "comprehensive_net": round(balance + realized_pnl, 2),
    }


def category_totals(flows):
    by_id = defaultdict(float)
    uncat_income = 0.0
    uncat_expense = 0.0
    for f in flows:
        if f["category_id"]:
            by_id[f["category_id"]] += f["amount"]
        elif f["type"] == "income":
            uncat_income += f["amount"]
        else:
            uncat_expense += f["amount"]
    return {
        "by_id": {k: round(v, 2) for k, v in by_id.items()},
        "uncat_income": round(uncat_income, 2),
        "uncat_expense": round(uncat_expense, 2),
    }


def bills_data(conn, month: str):
    flows = month_flows(conn, month)
    return {
        "month": month,
        "flows": flows,
        "summary": summarize(flows),
        "totals": category_totals(flows),
        "counts": {
            "all": len(flows),
            "income": sum(1 for f in flows if f["type"] == "income"),
            "expense": sum(1 for f in flows if f["type"] == "expense"),
            "uncategorized": sum(1 for f in flows if not f["category_id"]),
        },
    }
