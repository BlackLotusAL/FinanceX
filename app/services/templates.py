"""每月固定收支模板：维护与一键生成本月流水。"""
from ..storage import db
from . import ledger


def list_for_month(conn, month=None):
    items = db.rows(conn.execute(
        "SELECT t.*, c.name AS cat_name, c.grp FROM templates t "
        "LEFT JOIN categories c ON c.id = t.category_id "
        "ORDER BY t.sort, t.day, t.id"
    ))
    if month:
        existing = {
            (f["merchant"], f["category_id"])
            for f in ledger.month_flows(conn, month)
        }
        for it in items:
            tdate, clamped = ledger.clamp_day(it["day"], month)
            it["target_date"] = tdate
            it["clamped"] = clamped
            it["exists"] = (it["merchant"], it["category_id"]) in existing
    return items


def _check_template(conn, data):
    try:
        day = int(data.get("day"))
    except (TypeError, ValueError):
        raise ValueError("每月日期应为 1 到 31 的整数")
    if not (1 <= day <= 31):
        raise ValueError("每月日期应为 1 到 31 的整数")
    typ = data.get("type")
    cat = ledger.validate_flow_category(conn, typ, data.get("category_id"))
    merchant = (data.get("merchant") or "").strip()
    if not merchant:
        raise ValueError("请填写名称或商户")
    amount = round(float(data["amount"]), 2)
    desc = (data.get("description") or "").strip()
    return day, typ, cat, merchant, desc, amount


def create(conn, data):
    day, typ, cat, merchant, desc, amount = _check_template(conn, data)
    sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM templates").fetchone()[0]
    cur = conn.execute(
        "INSERT INTO templates(day, type, category_id, merchant, description, amount, sort) "
        "VALUES (?,?,?,?,?,?,?)",
        (day, typ, cat, merchant, desc, amount, sort),
    )
    conn.commit()
    return {"id": cur.lastrowid}


def update(conn, tid: int, data):
    if not conn.execute("SELECT 1 FROM templates WHERE id=?", (tid,)).fetchone():
        raise LookupError("模板不存在")
    day, typ, cat, merchant, desc, amount = _check_template(conn, data)
    conn.execute(
        "UPDATE templates SET day=?, type=?, category_id=?, merchant=?, description=?, amount=? WHERE id=?",
        (day, typ, cat, merchant, desc, amount, tid),
    )
    conn.commit()
    return {"ok": True}


def delete(conn, tid: int):
    cur = conn.execute("DELETE FROM templates WHERE id=?", (tid,))
    if cur.rowcount == 0:
        raise LookupError("模板不存在")
    conn.commit()
    return {"ok": True}


def apply(conn, month: str, items):
    ts = db.now()
    n = 0
    for it in items:
        tpl = db.one(conn.execute("SELECT * FROM templates WHERE id=?", (int(it["id"]),)))
        if not tpl:
            continue
        amt = round(float(it.get("amount", tpl["amount"])), 2)
        tdate, _ = ledger.clamp_day(tpl["day"], month)
        conn.execute(
            "INSERT INTO flows(date, amount, type, category_id, source, merchant, description, tag, created, updated)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tdate, amt, tpl["type"], tpl["category_id"], "template",
             tpl["merchant"], tpl["description"], "固定收支", ts, ts),
        )
        n += 1
    conn.commit()
    return {"count": n}
