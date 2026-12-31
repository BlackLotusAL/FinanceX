"""24 个极简 JSON API 路由定义与入参校验。"""
import re
from datetime import date as Date

from .. import __version__, config
from ..services import importer, ledger, reports, stocktake, templates
from ..storage import backup, db

ROUTES = []


class ApiError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def route(method: str, pattern: str):
    def deco(fn):
        ROUTES.append((method, re.compile(f"^{pattern}$"), fn))
        return fn
    return deco


def _num(v, name="金额") -> float:
    try:
        if isinstance(v, str):
            v = v.replace(",", "").replace("−", "-").replace("¥", "").strip()
        return float(v)
    except (TypeError, ValueError):
        raise ApiError(f"{name}不是有效数字")


def _date(v) -> str:
    try:
        return Date.fromisoformat(str(v).strip()).isoformat()
    except ValueError:
        raise ApiError("日期格式应为 YYYY-MM-DD")


def _month(v, default=None) -> str:
    s = (v or default or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}", s):
        raise ApiError("月份格式应为 YYYY-MM")
    return s


# ---------- 基础与总览 ----------

@route("GET", "/api/meta")
def meta(conn, q, b):
    return {
        "version": __version__,
        "today": Date.today().isoformat(),
        "db": str(config.DB_PATH),
        "groups": [
            {"id": g, "type": db.GRP_TYPE[g], "label": db.GRP_LABELS[g]}
            for g in db.GRP_ORDER
        ],
        "categories": ledger.categories(conn),
        "accounts": stocktake.visible_accounts(conn),
    }


@route("GET", "/api/overview")
def overview(conn, q, b):
    return stocktake.overview(conn, q.get("month") or None)


# ---------- 账单与流水 ----------

@route("GET", "/api/bills")
def bills(conn, q, b):
    month = _month(q.get("month"), Date.today().strftime("%Y-%m"))
    return ledger.bills_data(conn, month)


@route("POST", "/api/flows")
def flow_create(conn, q, b):
    typ = b.get("type")
    cat = ledger.validate_flow_category(conn, typ, b.get("category_id"))
    ts = db.now()
    cur = conn.execute(
        "INSERT INTO flows(date, amount, type, category_id, source, merchant, description, tag, created, updated)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            _date(b.get("date")),
            round(_num(b.get("amount")), 2),
            typ,
            cat,
            "manual",
            (b.get("merchant") or "").strip(),
            (b.get("description") or "").strip(),
            "",
            ts,
            ts,
        ),
    )
    conn.commit()
    return {"id": cur.lastrowid}


@route("PUT", r"/api/flows/(\d+)")
def flow_update(conn, q, b, fid):
    cur_row = db.one(conn.execute("SELECT * FROM flows WHERE id=?", (fid,)))
    if not cur_row:
        raise ApiError("流水不存在", 404)
    typ = b.get("type", cur_row["type"])
    cat_in = b["category_id"] if "category_id" in b else cur_row["category_id"]
    cat = ledger.validate_flow_category(conn, typ, cat_in)
    date_s = _date(b["date"]) if "date" in b else cur_row["date"]
    amount = round(_num(b["amount"]), 2) if "amount" in b else cur_row["amount"]
    merchant = (b["merchant"] if "merchant" in b else cur_row["merchant"] or "").strip()
    desc = (b["description"] if "description" in b else cur_row["description"] or "").strip()
    conn.execute(
        "UPDATE flows SET date=?, amount=?, type=?, category_id=?, merchant=?, description=?, updated=? WHERE id=?",
        (date_s, amount, typ, cat, merchant, desc, db.now(), fid),
    )
    conn.commit()
    return {"ok": True}


@route("DELETE", r"/api/flows/(\d+)")
def flow_delete(conn, q, b, fid):
    cur = conn.execute("DELETE FROM flows WHERE id=?", (fid,))
    if cur.rowcount == 0:
        raise ApiError("流水不存在", 404)
    conn.commit()
    return {"ok": True}


# ---------- 固定收支模板 ----------

@route("GET", "/api/templates")
def templates_list(conn, q, b):
    month = q.get("month") or None
    if month:
        month = _month(month)
    return {"month": month, "items": templates.list_for_month(conn, month)}


@route("POST", "/api/templates")
def templates_create(conn, q, b):
    b = {**b, "amount": _num(b.get("amount"))}
    return templates.create(conn, b)


@route("PUT", r"/api/templates/(\d+)")
def templates_update(conn, q, b, tid):
    b = {**b, "amount": _num(b.get("amount"))}
    return templates.update(conn, tid, b)


@route("DELETE", r"/api/templates/(\d+)")
def templates_delete(conn, q, b, tid):
    return templates.delete(conn, tid)


@route("POST", "/api/templates/apply")
def templates_apply(conn, q, b):
    month = _month(b.get("month"))
    items = []
    for it in b.get("items", []):
        row = {"id": int(it["id"])}
        if "amount" in it:
            row["amount"] = _num(it["amount"])
        items.append(row)
    return templates.apply(conn, month, items)


# ---------- 账单导入 ----------

@route("POST", "/api/import/preview")
def import_preview(conn, q, b):
    return importer.preview(conn, b.get("files", []))


@route("POST", "/api/import/confirm")
def import_confirm(conn, q, b):
    rows = []
    for r in b.get("rows", []):
        rows.append({
            **r,
            "date": _date(r.get("date")),
            "amount": _num(r.get("amount")),
        })
    return importer.confirm(conn, rows)


# ---------- 账户与记余额 ----------

@route("POST", "/api/accounts")
def account_create(conn, q, b):
    return stocktake.create_account(conn, b.get("name", ""), b.get("note", ""))


@route("PUT", r"/api/accounts/(\d+)")
def account_update(conn, q, b, aid):
    return stocktake.update_account(conn, aid, b.get("name"), b.get("note"))


@route("DELETE", r"/api/accounts/(\d+)")
def account_remove(conn, q, b, aid):
    return stocktake.remove_account(conn, aid)


@route("GET", "/api/stocktake")
def stocktake_get(conn, q, b):
    month = _month(q.get("month"), ledger.default_stock_month())
    return stocktake.stocktake_form(conn, month)


@route("POST", "/api/stocktake")
def stocktake_save(conn, q, b):
    month = _month(b.get("month"))
    date_s = _date(b.get("date"))
    balances = []
    for it in b.get("balances", []):
        v = it.get("balance")
        balances.append({
            "account_id": int(it["account_id"]),
            "balance": None if v in (None, "") else _num(v, "余额"),
        })
    return stocktake.save_stocktake(conn, month, date_s, balances)


# ---------- 利润表 ----------

@route("GET", "/api/is")
def income_statement(conn, q, b):
    year = q.get("year") or str(Date.today().year)
    return reports.income_statement(conn, year)


# ---------- 分类、备份与导出 ----------

@route("POST", "/api/categories")
def cat_create(conn, q, b):
    grp = b.get("grp")
    if grp not in db.GRP_TYPE:
        raise ApiError("性质组无效")
    name = (b.get("name") or "").strip()
    if not name:
        raise ApiError("请填写分类名称")
    kind = db.GRP_TYPE[grp]
    same_grps = [g for g, t in db.GRP_TYPE.items() if t == kind]
    marks = ",".join("?" * len(same_grps))
    if conn.execute(
        f"SELECT 1 FROM categories WHERE grp IN ({marks}) AND name=?",
        [*same_grps, name],
    ).fetchone():
        raise ApiError("同名分类已存在")
    sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories WHERE grp=?", (grp,)).fetchone()[0]
    cur = conn.execute("INSERT INTO categories(grp, name, sort) VALUES (?,?,?)", (grp, name, sort))
    conn.commit()
    return {"id": cur.lastrowid}


@route("PUT", r"/api/categories/(\d+)")
def cat_update(conn, q, b, cid):
    c = db.one(conn.execute("SELECT * FROM categories WHERE id=?", (cid,)))
    if not c:
        raise ApiError("分类不存在", 404)
    name = (b.get("name") or "").strip()
    if not name:
        raise ApiError("名称不能为空")
    kind = db.GRP_TYPE[c["grp"]]
    same_grps = [g for g, t in db.GRP_TYPE.items() if t == kind]
    marks = ",".join("?" * len(same_grps))
    if conn.execute(
        f"SELECT 1 FROM categories WHERE grp IN ({marks}) AND name=? AND id != ?",
        [*same_grps, name, cid],
    ).fetchone():
        raise ApiError("同名分类已存在")
    conn.execute("UPDATE categories SET name=? WHERE id=?", (name, cid))
    conn.commit()
    return {"ok": True}


@route("DELETE", r"/api/categories/(\d+)")
def cat_delete(conn, q, b, cid):
    c = db.one(conn.execute("SELECT * FROM categories WHERE id=?", (cid,)))
    if not c:
        raise ApiError("分类不存在", 404)
    n = conn.execute("SELECT COUNT(*) FROM flows WHERE category_id=?", (cid,)).fetchone()[0]
    if n:
        raise ApiError(f"「{c['name']}」还有 {n} 笔流水，请先把它们改到别的分类")
    t_n = conn.execute("SELECT COUNT(*) FROM templates WHERE category_id=?", (cid,)).fetchone()[0]
    if t_n:
        raise ApiError(f"「{c['name']}」正被 {t_n} 条固定收支模板使用，请先修改对应模板")
    conn.execute("DELETE FROM categories WHERE id=?", (cid,))
    conn.commit()
    return {"ok": True}


@route("GET", "/api/backups")
def backups_list(conn, q, b):
    return {"items": backup.listing(), "dir": str(config.BACKUP_DIR)}
