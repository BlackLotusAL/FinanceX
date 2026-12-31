"""账户管理、月度人民币余额快照与总览数据。"""
from ..storage import backup, db
from . import ledger


# ---------- 账户 ----------

def visible_accounts(conn):
    return db.rows(conn.execute("SELECT * FROM accounts WHERE hidden = 0 ORDER BY sort, id"))


def create_account(conn, name: str, note: str = ""):
    name = (name or "").strip()
    if not name:
        raise ValueError("请填写账户名称")
    sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM accounts").fetchone()[0]
    cur = conn.execute(
        "INSERT INTO accounts(name, note, hidden, sort, created) VALUES (?,?,0,?,?)",
        (name, (note or "").strip(), sort, db.now()),
    )
    conn.commit()
    return {"id": cur.lastrowid}


def update_account(conn, aid: int, name=None, note=None):
    acc = db.one(conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)))
    if not acc:
        raise LookupError("账户不存在")
    new_name = (acc["name"] if name is None else str(name)).strip()
    if not new_name:
        raise ValueError("账户名称不能为空")
    new_note = acc["note"] if note is None else str(note).strip()
    conn.execute("UPDATE accounts SET name=?, note=? WHERE id=?", (new_name, new_note, aid))
    conn.commit()
    return {"ok": True}


def remove_account(conn, aid: int):
    acc = db.one(conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)))
    if not acc:
        raise LookupError("账户不存在")
    has_snap = conn.execute(
        "SELECT 1 FROM snap_balances WHERE account_id=? LIMIT 1", (aid,)
    ).fetchone()
    if has_snap:
        conn.execute("UPDATE accounts SET hidden=1 WHERE id=?", (aid,))
        mode = "hidden"
    else:
        conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
        mode = "deleted"
    conn.commit()
    return {"ok": True, "mode": mode}


# ---------- 快照与总览 ----------

def snapshot_months(conn):
    return [r[0] for r in conn.execute("SELECT month FROM snapshots ORDER BY month")]


def _snap_balance_map(conn, month: str):
    return {
        r["account_id"]: r["balance"]
        for r in conn.execute("SELECT account_id, balance FROM snap_balances WHERE month=?", (month,))
    }


def snapshot_detail(conn, month: str):
    snap = db.one(conn.execute("SELECT * FROM snapshots WHERE month=?", (month,)))
    if not snap:
        return None
    prev_m = ledger.month_add(month, -1)
    prev_exists = conn.execute("SELECT 1 FROM snapshots WHERE month=?", (prev_m,)).fetchone() is not None
    prev_bal = _snap_balance_map(conn, prev_m) if prev_exists else {}

    rows = db.rows(conn.execute(
        "SELECT b.account_id, b.balance, a.name, a.note, a.hidden "
        "FROM snap_balances b JOIN accounts a ON a.id = b.account_id "
        "WHERE b.month=? ORDER BY a.sort, a.id",
        (month,),
    ))
    net = 0.0
    pos_total = 0.0
    missing = 0
    for r in rows:
        v = r["balance"]
        if v is None:
            missing += 1
        else:
            net += v
            if v > 0:
                pos_total += v
    items = []
    for r in rows:
        v = r["balance"]
        pv = prev_bal.get(r["account_id"]) if prev_exists else None
        delta = (v - pv) if (v is not None and pv is not None) else None
        share = (v / pos_total) if (v is not None and v > 0 and pos_total > 0) else 0.0
        items.append({
            "account_id": r["account_id"],
            "name": r["name"],
            "note": r["note"],
            "hidden": bool(r["hidden"]),
            "balance": v,
            "prev": pv,
            "delta": round(delta, 2) if delta is not None else None,
            "share": share,
        })
    return {
        "month": month,
        "date": snap["date"],
        "items": items,
        "net": round(net, 2),
        "positive_total": round(pos_total, 2),
        "missing": missing,
        "accounts": len(items),
    }


def overview(conn, month=None):
    months = snapshot_months(conn)
    dm = ledger.default_stock_month()
    if not months:
        return {"empty": True, "default_month": dm}
    nets = {
        r["month"]: round(r["net"] or 0.0, 2)
        for r in conn.execute(
            "SELECT s.month, COALESCE(SUM(b.balance), 0) AS net "
            "FROM snapshots s LEFT JOIN snap_balances b ON b.month = s.month "
            "GROUP BY s.month"
        )
    }
    latest = months[-1]
    selected = month if (month and month in nets) else latest
    detail = snapshot_detail(conn, selected)

    prev_m = ledger.month_add(selected, -1)
    prev = {"month": prev_m, "net": nets[prev_m]} if prev_m in nets else None

    year = selected[:4]
    base_m = f"{int(year) - 1}-12"
    if base_m not in nets:
        earlier = [m for m in months if m.startswith(year) and m < selected]
        base_m = earlier[0] if earlier else None
    base = {"month": base_m, "net": nets[base_m]} if (base_m and base_m != selected) else None

    series = []
    cur = months[0]
    while cur <= latest:
        series.append({"month": cur, "net": nets.get(cur)})
        cur = ledger.month_add(cur, 1)

    return {
        "empty": False,
        "months": months,
        "latest": latest,
        "month": selected,
        "detail": detail,
        "prev": prev,
        "base": base,
        "series": series,
        "default_month": dm,
    }


# ---------- 记余额（盘点抽屉） ----------

def stocktake_form(conn, month: str):
    snap = db.one(conn.execute("SELECT * FROM snapshots WHERE month=?", (month,)))
    saved_bal = _snap_balance_map(conn, month) if snap else {}
    prev_row = conn.execute(
        "SELECT month FROM snapshots WHERE month < ? ORDER BY month DESC LIMIT 1", (month,)
    ).fetchone()
    prev_month = prev_row[0] if prev_row else None
    prev_bal = _snap_balance_map(conn, prev_month) if prev_month else {}

    accounts = []
    for a in conn.execute("SELECT * FROM accounts ORDER BY sort, id"):
        a = dict(a)
        if a["hidden"] and a["id"] not in saved_bal:
            continue
        a["prev"] = prev_bal.get(a["id"])
        a["value"] = saved_bal.get(a["id"]) if snap else None
        accounts.append(a)

    return {
        "month": month,
        "default_month": ledger.default_stock_month(),
        "snapshot": {"date": snap["date"]} if snap else None,
        "prev_month": prev_month,
        "accounts": accounts,
    }


def save_stocktake(conn, month: str, date_str: str, balances):
    with db.lock():
        exists = conn.execute("SELECT 1 FROM snapshots WHERE month=?", (month,)).fetchone() is not None
        if exists:
            backup.create("stocktake")
        ts = db.now()
        conn.execute(
            "INSERT INTO snapshots(month, date, created, updated) VALUES (?,?,?,?) "
            "ON CONFLICT(month) DO UPDATE SET date=excluded.date, updated=excluded.updated",
            (month, date_str, ts, ts),
        )
        conn.execute("DELETE FROM snap_balances WHERE month=?", (month,))
        for b in balances:
            v = b.get("balance")
            val = None if v in (None, "") else round(float(v), 2)
            conn.execute(
                "INSERT INTO snap_balances(month, account_id, balance) VALUES (?,?,?)",
                (month, int(b["account_id"]), val),
            )
        conn.commit()
    return {"month": month, "overwritten": exists}
