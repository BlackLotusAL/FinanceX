"""年度利润表与全量流水 CSV 导出。"""
import csv
import io
from collections import defaultdict
from datetime import date as Date

from ..storage import db
from . import ledger, parsers


def years(conn):
    ys = {r[0] for r in conn.execute("SELECT DISTINCT substr(date, 1, 4) FROM flows")}
    ys.add(str(Date.today().year))
    return sorted(ys, reverse=True)


def income_statement(conn, year: str):
    last_row = conn.execute(
        "SELECT MAX(substr(date, 6, 2)) FROM flows WHERE substr(date, 1, 4)=?", (year,)
    ).fetchone()
    last = int(last_row[0] or 0)
    months = list(range(1, last + 1))

    flows = db.rows(conn.execute(
        "SELECT f.*, c.grp FROM flows f LEFT JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 4)=?",
        (year,),
    ))
    cells = defaultdict(lambda: [0.0] * 12)
    uncat_income = [0.0] * 12
    uncat_expense = [0.0] * 12
    by_month = defaultdict(list)

    for f in flows:
        m = int(f["date"][5:7])
        by_month[m].append(f)
        if f["category_id"]:
            cells[f["category_id"]][m - 1] += f["amount"]
        elif f["type"] == "income":
            uncat_income[m - 1] += f["amount"]
        else:
            uncat_expense[m - 1] += f["amount"]

    summary = {m: ledger.summarize(by_month[m]) for m in months}
    total = ledger.summarize(flows)
    return {
        "year": year,
        "months": months,
        "categories": ledger.categories(conn),
        "cells": {k: [round(x, 2) for x in v] for k, v in cells.items()},
        "uncat": {
            "income": [round(x, 2) for x in uncat_income],
            "expense": [round(x, 2) for x in uncat_expense],
        },
        "summary": summary,
        "total": total,
        "years": years(conn),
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
