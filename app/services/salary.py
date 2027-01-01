"""月度工资单服务：上下两块结构（收入项 + 五险一金/个税扣款项），支持一键引用上月与覆盖保存。"""
from __future__ import annotations

from ..storage import db
from . import ledger

SALARY_INCOME_DEFAULTS = [
    ("基本工资", "基本工资"),
    ("绩效工资", "绩效与奖金"),
    ("加班费", "绩效与奖金"),
    ("奖金 / 补贴", "绩效与奖金"),
]

SALARY_DEDUCT_DEFAULTS = [
    ("养老保险", "养老保险"),
    ("医疗保险", "医疗保险"),
    ("失业保险", "失业保险"),
    ("住房公积金", "住房公积金"),
    ("个人所得税", "个人所得税"),
]


def ensure_salary_categories(conn) -> dict[str, int]:
    """确保五险一金拆分后的扣款分类与工资收入分类存在，返回 name -> id 映射。"""
    # 若库中已有旧名「公积金」而无「住房公积金」，平滑重命名为「住房公积金」保持历史关联不断裂
    old_gjj = conn.execute("SELECT id FROM categories WHERE grp='deduct' AND name='公积金'").fetchone()
    new_gjj = conn.execute("SELECT id FROM categories WHERE grp='deduct' AND name='住房公积金'").fetchone()
    if old_gjj and not new_gjj:
        conn.execute("UPDATE categories SET name='住房公积金' WHERE id=?", (old_gjj[0],))

    needed = [
        ("salary", "基本工资"),
        ("salary", "绩效与奖金"),
        ("deduct", "养老保险"),
        ("deduct", "医疗保险"),
        ("deduct", "失业保险"),
        ("deduct", "住房公积金"),
        ("deduct", "个人所得税"),
    ]
    changed = bool(old_gjj and not new_gjj)
    for grp, name in needed:
        if not conn.execute("SELECT 1 FROM categories WHERE grp=? AND name=?", (grp, name)).fetchone():
            sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories WHERE grp=?", (grp,)).fetchone()[0]
            conn.execute("INSERT INTO categories(grp, name, sort) VALUES (?,?,?)", (grp, name, sort))
            changed = True

    # 统一工资减扣排序：养老保险 → 医疗保险 → 失业保险 → 住房公积金 → 个人所得税
    ded_order = {name: idx + 1 for idx, (_, name) in enumerate(SALARY_DEDUCT_DEFAULTS)}
    for r in db.rows(conn.execute("SELECT id, name, sort FROM categories WHERE grp='deduct'")):
        target = ded_order.get(r["name"], max(10, int(r["sort"] or 10)))
        if r["sort"] != target:
            conn.execute("UPDATE categories SET sort=? WHERE id=?", (target, r["id"]))
            changed = True

    if changed:
        conn.commit()

    return {
        r["name"]: r["id"]
        for r in db.rows(conn.execute("SELECT id, name FROM categories WHERE grp IN ('salary', 'deduct')"))
    }


def _month_salary_rows(conn, month: str) -> tuple[list[dict], list[dict], str]:
    rows = db.rows(conn.execute(
        "SELECT f.id, f.date, f.type, f.category_id, c.grp, c.name AS cat_name, "
        "f.merchant, f.description, f.amount "
        "FROM flows f JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 7) = ? AND c.grp IN ('salary', 'deduct') "
        "ORDER BY CASE WHEN c.grp='salary' THEN 0 ELSE 1 END, f.id",
        (month,),
    ))
    inc, ded = [], []
    pay_date = ""
    for r in rows:
        if not pay_date:
            pay_date = r["date"]
        label = (r["description"] or r["cat_name"] or r["merchant"] or "").strip()
        item = {
            "label": label,
            "category_id": r["category_id"],
            "cat_name": r["cat_name"],
            "amount": round(float(r["amount"]), 2),
        }
        if r["grp"] == "salary":
            inc.append(item)
        else:
            ded.append(item)
    return inc, ded, pay_date


def _find_prev_salary_month(conn, month: str) -> str | None:
    r = conn.execute(
        "SELECT MAX(substr(f.date, 1, 7)) FROM flows f "
        "JOIN categories c ON c.id = f.category_id "
        "WHERE c.grp IN ('salary', 'deduct') AND substr(f.date, 1, 7) < ?",
        (month,),
    ).fetchone()
    if r and r[0]:
        return r[0]
    r2 = conn.execute(
        "SELECT MAX(substr(f.date, 1, 7)) FROM flows f "
        "JOIN categories c ON c.id = f.category_id "
        "WHERE c.grp IN ('salary', 'deduct') AND substr(f.date, 1, 7) != ?",
        (month,),
    ).fetchone()
    return r2[0] if (r2 and r2[0]) else None


def _build_default_rows(cat_map: dict[str, int]) -> tuple[list[dict], list[dict]]:
    inc = [
        {"label": lbl, "category_id": cat_map.get(cname), "cat_name": cname, "amount": None}
        for lbl, cname in SALARY_INCOME_DEFAULTS
    ]
    ded = [
        {"label": lbl, "category_id": cat_map.get(cname), "cat_name": cname, "amount": None}
        for lbl, cname in SALARY_DEDUCT_DEFAULTS
    ]
    return inc, ded


def _normalize_deduct_from_prev(prev_ded: list[dict], cat_map: dict[str, int]) -> tuple[list[dict], float | None]:
    """将上月扣款映射到标准五险一金+个税结构；若上月为合并「社保」，保留提示额供拆分。"""
    by_name = {}
    extra = []
    old_social = None
    for d in prev_ded:
        cname = d["cat_name"] or d["label"]
        if cname == "社保":
            old_social = (old_social or 0.0) + d["amount"]
        elif cname in ("养老保险", "医疗保险", "失业保险", "住房公积金", "公积金", "个人所得税"):
            norm = "住房公积金" if cname == "公积金" else cname
            by_name[norm] = round(by_name.get(norm, 0.0) + d["amount"], 2)
        else:
            extra.append(d)

    out = []
    for lbl, cname in SALARY_DEDUCT_DEFAULTS:
        out.append({
            "label": lbl,
            "category_id": cat_map.get(cname),
            "cat_name": cname,
            "amount": by_name.get(cname),
        })
    out.extend(extra)
    return out, (round(old_social, 2) if old_social else None)


def get_sheet(conn, month: str) -> dict:
    cat_map = ensure_salary_categories(conn)
    inc, ded, pay_date = _month_salary_rows(conn, month)
    has_existing = bool(inc or ded)

    if has_existing:
        # 补齐标准扣款项中尚未出现的空行，方便用户在已有月基础上补充拆分
        seen_ded = {d["cat_name"] for d in ded}
        for lbl, cname in SALARY_DEDUCT_DEFAULTS:
            if cname not in seen_ded and "社保" not in seen_ded:
                ded.append({"label": lbl, "category_id": cat_map.get(cname), "cat_name": cname, "amount": None})
    else:
        inc, ded = _build_default_rows(cat_map)
        pay_date, _ = ledger.clamp_day(15, month)

    prev_month = _find_prev_salary_month(conn, month)
    prev_bundle = None
    if prev_month:
        p_inc, p_ded, p_date = _month_salary_rows(conn, prev_month)
        p_ded_norm, old_social = _normalize_deduct_from_prev(p_ded, cat_map)
        p_day = int(p_date[8:10]) if len(p_date) >= 10 else 15
        mapped_date, _ = ledger.clamp_day(p_day, month)
        prev_bundle = {
            "month": prev_month,
            "date": mapped_date,
            "income_items": p_inc,
            "deduct_items": p_ded_norm,
            "old_social_total": old_social,
        }

    salary_cats = db.rows(conn.execute(
        "SELECT id, grp, name FROM categories WHERE grp IN ('salary', 'deduct') ORDER BY sort, id"
    ))
    return {
        "month": month,
        "date": pay_date,
        "has_existing": has_existing,
        "income_items": inc,
        "deduct_items": ded,
        "prev": prev_bundle,
        "categories": salary_cats,
    }


def _infer_category_id(typ: str, label: str, cat_map: dict[str, int]) -> int:
    lbl = (label or "").strip()
    if typ == "income":
        if "基本" in lbl or "底薪" in lbl:
            return cat_map.get("基本工资") or next(iter(cat_map.values()))
        return cat_map.get("绩效与奖金") or cat_map.get("基本工资") or next(iter(cat_map.values()))
    for kw, cname in (
        ("养老", "养老保险"),
        ("医疗", "医疗保险"),
        ("医保", "医疗保险"),
        ("失业", "失业保险"),
        ("公积金", "住房公积金"),
        ("税", "个人所得税"),
        ("社保", "社保"),
    ):
        if kw in lbl and cname in cat_map:
            return cat_map[cname]
    return cat_map.get("个人所得税") or cat_map.get("养老保险") or next(iter(cat_map.values()))


def save_sheet(conn, month: str, date_s: str, income_items: list[dict], deduct_items: list[dict]) -> dict:
    if not date_s.startswith(month):
        raise ValueError(f"发薪日期须位于 {month} 内")
    cat_map = ensure_salary_categories(conn)

    to_insert = []
    gross = 0.0
    total_ded = 0.0

    for item in income_items:
        amt = float(item.get("amount") or 0)
        if abs(amt) <= 0.004:
            continue
        lbl = (item.get("label") or "").strip() or "工资收入"
        raw_cid = item.get("category_id")
        cid = ledger.validate_flow_category(conn, "income", raw_cid) if raw_cid else _infer_category_id("income", lbl, cat_map)
        amt = round(amt, 2)
        gross += amt
        to_insert.append(("income", cid, lbl, amt))

    for item in deduct_items:
        amt = float(item.get("amount") or 0)
        if abs(amt) <= 0.004:
            continue
        lbl = (item.get("label") or "").strip() or "工资扣款"
        raw_cid = item.get("category_id")
        cid = ledger.validate_flow_category(conn, "expense", raw_cid) if raw_cid else _infer_category_id("expense", lbl, cat_map)
        amt = round(amt, 2)
        total_ded += amt
        to_insert.append(("expense", cid, lbl, amt))

    if not to_insert:
        raise ValueError("请至少填写一项非零的收入或扣款")

    with db.lock():
        ts = db.now()
        # 仅替换当月 salary / deduct 分类下的工资条记录，不影响当月日常消费或其他收入
        conn.execute(
            "DELETE FROM flows WHERE substr(date, 1, 7) = ? "
            "AND category_id IN (SELECT id FROM categories WHERE grp IN ('salary', 'deduct'))",
            (month,),
        )
        for typ, cid, lbl, amt in to_insert:
            conn.execute(
                "INSERT INTO flows(date, amount, type, category_id, source, merchant, description, tag, created, updated)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (date_s, amt, typ, cid, "manual", "工资单", lbl, "工资单", ts, ts),
            )
        conn.commit()

    return {
        "count": len(to_insert),
        "gross_income": round(gross, 2),
        "total_deduct": round(total_ded, 2),
        "net_pay": round(gross - total_ded, 2),
    }
