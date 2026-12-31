"""导入预览与入账：非收支默认跳过、订单号精确去重、按商户预填。"""
import base64

from ..storage import backup, db
from . import ledger, parsers


def prefill(conn, merchant: str):
    r = conn.execute(
        "SELECT type, category_id FROM flows WHERE merchant = ? "
        "ORDER BY date DESC, id DESC LIMIT 1",
        (merchant,),
    ).fetchone()
    return dict(r) if r else None


def preview(conn, files):
    out_files, rows, errors = [], [], []
    for f in files:
        name = f.get("name", "未命名")
        try:
            data = base64.b64decode(f["data"])
            kind, parsed = parsers.parse(name, data)
        except parsers.ParseError as e:
            errors.append({"file": name, "error": str(e)})
            continue
        except Exception as e:
            errors.append({"file": name, "error": f"解析失败：{e}"})
            continue
        enc = ""
        if kind == "alipay":
            try:
                data.decode("utf-8")
                enc = "UTF-8"
            except UnicodeDecodeError:
                enc = "GBK"
        out_files.append({"name": name, "source": kind, "count": len(parsed), "encoding": enc})
        for p in parsed:
            p["file"] = name
            rows.append(p)

    existing = {
        (r[0], r[1])
        for r in conn.execute("SELECT source, order_no FROM flows WHERE order_no IS NOT NULL")
    }
    seen = set()
    for i, r in enumerate(rows):
        r["id"] = i
        r["category_id"] = None
        r["prefilled"] = False
        if r["skipped"]:
            r["state"] = "skipped"
            r["checked"] = False
            continue
        if r["order_no"]:
            key = (r["source"], r["order_no"])
            if key in existing or key in seen:
                r["state"] = "duplicate"
                r["checked"] = False
                continue
            seen.add(key)
        if r["non_io"]:
            r["state"] = "non_io"
            r["checked"] = False
        else:
            r["state"] = "ok"
            r["checked"] = True
        p = prefill(conn, r["merchant"])
        if p:
            r["type"] = p["type"]
            r["category_id"] = p["category_id"]
            r["prefilled"] = True

    stats = {
        "parsed": len(rows),
        "ok": sum(1 for r in rows if r["state"] == "ok"),
        "non_io": sum(1 for r in rows if r["state"] == "non_io"),
        "skipped": sum(1 for r in rows if r["state"] == "skipped"),
        "duplicate": sum(1 for r in rows if r["state"] == "duplicate"),
        "uncategorized": sum(1 for r in rows if r["checked"] and not r["category_id"]),
    }
    return {"files": out_files, "rows": rows, "errors": errors, "stats": stats}


def confirm(conn, rows):
    validated = []
    for r in rows:
        typ = r["type"]
        cat = ledger.validate_flow_category(conn, typ, r.get("category_id"))
        validated.append({
            "date": r["date"],
            "amount": round(float(r["amount"]), 2),
            "type": typ,
            "category_id": cat,
            "source": r["source"],
            "order_no": r.get("order_no") or None,
            "merchant": (r.get("merchant") or "").strip(),
            "description": (r.get("description") or "").strip(),
        })

    with db.lock():
        backup.create("import")
        ts = db.now()
        n = 0
        for r in validated:
            if r["order_no"] and conn.execute(
                "SELECT 1 FROM flows WHERE source=? AND order_no=?",
                (r["source"], r["order_no"]),
            ).fetchone():
                continue
            conn.execute(
                "INSERT INTO flows(date,amount,type,category_id,source,order_no,merchant,description,tag,created,updated)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    r["date"], r["amount"], r["type"], r["category_id"], r["source"],
                    r["order_no"], r["merchant"], r["description"], "", ts, ts,
                ),
            )
            n += 1
        conn.commit()
    return {"count": n}
