"""极简 JSON API 路由定义与入参校验。"""
import re
from datetime import date as Date

from .. import __version__, config
from ..services import balance_sheet, importer, ledger, reports, salary, trading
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
        "latest_month": reports.latest_flow_month(conn),
        "db": str(config.DB_PATH),
        "groups": [
            {"id": g, "type": db.GRP_TYPE[g], "label": db.GRP_LABELS[g]}
            for g in db.GRP_ORDER
        ],
        "categories": ledger.categories(conn),
        "fx_rates": trading.get_fx_rates(conn),
        "trading_accounts": db.rows(conn.execute("SELECT id, name, currency, category FROM trading_accounts ORDER BY sort")),
    }


@route("GET", "/api/overview")
def overview(conn, q, b):
    return reports.overview_data(conn, q.get("year") or None)


@route("GET", "/api/balance-sheet")
def balance_sheet_view(conn, q, b):
    return balance_sheet.overview(conn, q.get("year") or None)


@route("GET", "/api/balance-sheet/snapshot")
def balance_sheet_snapshot_get(conn, q, b):
    month = _month(q.get("month"), reports.latest_flow_month(conn))
    return balance_sheet.get_snapshot(conn, month)


@route("POST", "/api/balance-sheet/snapshot")
def balance_sheet_snapshot_save(conn, q, b):
    month = _month(b.get("month"))
    items = b.get("items") or []
    return balance_sheet.save_snapshot(conn, month, items)


@route("GET", "/api/sankey")
def sankey(conn, q, b):
    month = q.get("month") or None
    year = q.get("year") or None
    return reports.sankey_data(conn, month=month, year=year)


# ---------- 交易账户 ----------

@route("GET", "/api/trading")
def trading_view(conn, q, b):
    return trading.trading_overview(conn, q.get("year") or None)


# ---------- 账单与流水 ----------

@route("GET", "/api/bills")
def bills(conn, q, b):
    month = _month(q.get("month"), reports.latest_flow_month(conn))
    return ledger.bills_data(conn, month)


@route("GET", "/api/flows/search")
def flows_search(conn, q, b):
    y = q.get("year") or reports.latest_flow_year(conn)
    kw = (q.get("q") or "").strip().lower()
    rows = db.rows(conn.execute(
        "SELECT f.*, c.grp, c.name AS cat_name FROM flows f "
        "LEFT JOIN categories c ON c.id = f.category_id "
        "WHERE substr(f.date, 1, 4) = ? ORDER BY f.date DESC, f.id DESC",
        (y,),
    ))
    if kw:
        rows = [
            f for f in rows
            if kw in (f.get("merchant") or "").lower()
            or kw in (f.get("description") or "").lower()
            or kw in (f.get("cat_name") or "").lower()
            or kw in (f.get("tag") or "").lower()
        ]
    return {"year": y, "q": q.get("q") or "", "flows": rows, "summary": ledger.summarize(rows)}


@route("POST", "/api/flows/batch")
def flows_batch(conn, q, b):
    raw_ids = b.get("ids") or []
    ids = sorted({int(x) for x in raw_ids if str(x).isdigit()})
    if not ids:
        raise ApiError("请先选择至少一条流水")
    action = (b.get("action") or "").strip()
    marks = ",".join("?" * len(ids))
    with db.lock():
        if action == "delete":
            cur = conn.execute(f"DELETE FROM flows WHERE id IN ({marks})", ids)
            conn.commit()
            return {"ok": True, "count": cur.rowcount}
        if action == "categorize":
            cid = b.get("category_id")
            if cid in (None, ""):
                cur = conn.execute(
                    f"UPDATE flows SET category_id=NULL, updated=? WHERE id IN ({marks})",
                    [db.now(), *ids],
                )
                conn.commit()
                return {"ok": True, "count": cur.rowcount}
            cid = int(cid)
            cat_row = db.one(conn.execute("SELECT id, grp FROM categories WHERE id=?", (cid,)))
            if not cat_row:
                raise ApiError("分类不存在")
            target_type = db.GRP_TYPE[cat_row["grp"]]
            # 仅更新与分类收支类型一致的流水（防止误把收入标为支出分类）
            cur = conn.execute(
                f"UPDATE flows SET category_id=?, updated=? WHERE id IN ({marks}) AND type=?",
                [cid, db.now(), *ids, target_type],
            )
            conn.commit()
            return {"ok": True, "count": cur.rowcount}
    raise ApiError("不支持的批量操作")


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


# ---------- 工资单 ----------

@route("GET", "/api/salary")
def salary_get(conn, q, b):
    month = _month(q.get("month"), reports.latest_flow_month(conn))
    return salary.get_sheet(conn, month)


@route("POST", "/api/salary")
def salary_save(conn, q, b):
    month = _month(b.get("month"))
    date_s = _date(b.get("date"))
    inc = [{**x, "amount": _num(x["amount"]) if x.get("amount") not in (None, "") else 0.0} for x in b.get("income_items", [])]
    ded = [{**x, "amount": _num(x["amount"]) if x.get("amount") not in (None, "") else 0.0} for x in b.get("deduct_items", [])]
    return salary.save_sheet(conn, month, date_s, inc, ded)


# ---------- 账单导入 ----------

@route("POST", "/api/import/preview")
def import_preview(conn, q, b):
    return importer.preview(conn, b.get("files", []), passwords=b.get("passwords"))


@route("POST", "/api/import/confirm")
def import_confirm(conn, q, b):
    rows = []
    for r in b.get("rows", []):
        rows.append({
            **r,
            "date": _date(r.get("date")),
            "amount": _num(r.get("amount")),
        })
    payload = {
        "rows": rows,
        "trading": b.get("trading") or {},
        "verified_db_ids": b.get("verified_db_ids") or [],
    }
    return importer.confirm(conn, payload)


# ---------- 利润表 ----------

@route("GET", "/api/is")
def income_statement(conn, q, b):
    return reports.income_statement(conn, q.get("year") or None)


# ---------- 分类与备份 ----------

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
    conn.execute("DELETE FROM categories WHERE id=?", (cid,))
    conn.commit()
    return {"ok": True}


@route("GET", "/api/backups")
def backups_list(conn, q, b):
    return {"items": backup.listing(), "dir": str(config.BACKUP_DIR)}


@route("POST", "/api/backups")
def backups_create(conn, q, b):
    backup.create("manual")
    return {"ok": True, "items": backup.listing(), "dir": str(config.BACKUP_DIR)}


@route("POST", "/api/backups/restore")
def backups_restore(conn, q, b):
    fname = (b.get("file") or "").strip()
    backup.restore(fname)
    return {"ok": True, "restored": fname, "items": backup.listing(), "dir": str(config.BACKUP_DIR)}
