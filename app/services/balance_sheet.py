"""个人资产负债表服务：自动聚合 5 大交易账户最新快照 + 非交易资产/负债月末盘点。

汇率规则：各账户原币种存储，仅在本模块跨账户汇总（总览资产负债表）处按实时汇率折算一次人民币。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date as Date

from ..storage import db
from . import trading

BUCKET_META = [
    ("cash", "货币资金"),
    ("invest", "金融资产"),
    ("alt", "另类资产"),
    ("liability", "负债"),
]
BUCKET_LABELS = dict(BUCKET_META)

CCY_META = [
    ("CNY", "人民币 CNY"),
    ("HKD", "港币 HKD"),
    ("USD", "美元 USD"),
    ("CRYPTO", "加密货币"),
]
CCY_LABELS = dict(CCY_META)


def _history_snapshots(conn, year: str) -> dict[str, dict]:
    """读取 balance_history 中按月保存的历史结构快照（如从 Excel 回填的 1-7 月）。"""
    tbl = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='balance_history'"
    ).fetchone()
    if not tbl:
        return {}
    out: dict[str, dict] = {}
    for r in db.rows(conn.execute(
        "SELECT * FROM balance_history WHERE substr(month, 1, 4)=? ORDER BY month", (year,)
    )):
        out[r["month"]] = {
            "assets": round(float(r["assets"] or 0.0), 2),
            "liabilities": round(float(r["liabilities"] or 0.0), 2),
            "net_worth": round(float(r["net_worth"] or 0.0), 2),
            "bucket": json.loads(r["bucket_json"] or "{}"),
            "currency": json.loads(r["currency_json"] or "{}"),
            "platform": json.loads(r["platform_json"] or "{}"),
        }
    return out


def _compute_live_month_breakdown(conn, ym: str, rates: dict[str, float]) -> dict:
    """计算某一实时月份的总资产、总负债、净资产及按类别/币种/平台三套构成（净值口径）。"""
    tr_m = _latest_trading_as_of(conn, max_month=ym)
    m_items, _ = _manual_snapshot_for_month(conn, ym)

    buckets = {"cash": 0.0, "invest": 0.0, "alt": 0.0}
    ccys: dict[str, float] = defaultdict(float)
    platforms: dict[str, float] = defaultdict(float)
    liab = 0.0

    for aid, acct in tr_m.items():
        sp = _split_trading_to_buckets_and_ccy(conn, acct, rates)
        buckets["cash"] += sp["cash_cny"]
        buckets["invest"] += sp["inv_cny"]
        for ck, cv in sp["ccy_map"].items():
            ccys[ck] += cv
        tot_p = round(sp["cash_cny"] + sp["inv_cny"], 2)
        if tot_p > 0.01:
            platforms[acct["name"]] += tot_p

    for it in m_items:
        amt_cny = round(trading.to_cny(float(it["amount"] or 0.0), it["currency"], rates), 2)
        if abs(amt_cny) < 0.01:
            continue
        b = it["bucket"]
        ccy_k = it["currency"] if it["currency"] in CCY_LABELS else "CNY"
        if b == "liability":
            liab += abs(amt_cny)
            ccys[ccy_k] -= abs(amt_cny)
        else:
            buckets[b] = buckets.get(b, 0.0) + amt_cny
            ccys[ccy_k] += amt_cny
            platforms[it["name"]] += amt_cny

    assets = round(buckets["cash"] + buckets["invest"] + buckets["alt"], 2)
    liab = round(liab, 2)
    nw = round(assets - liab, 2)

    # 堆叠面积图净值口径：若有负债优先从货币资金扣除，保证堆叠顶边严格等于净资产
    if liab > 0.01:
        ded = min(buckets["cash"], liab)
        buckets["cash"] -= ded
        rem = liab - ded
        if rem > 0.01:
            buckets["invest"] = max(0.0, buckets["invest"] - rem)

    return {
        "assets": assets,
        "liabilities": liab,
        "net_worth": nw,
        "bucket": {k: round(v, 2) for k, v in buckets.items() if v > 0.01},
        "currency": {k: round(max(0.0, v), 2) for k, v in ccys.items() if v > 0.01},
        "platform": {k: round(max(0.0, v), 2) for k, v in platforms.items() if v > 0.01},
    }


def _latest_trading_as_of(conn, max_month: str | None = None) -> dict[str, dict]:
    """返回每个交易账户在 <= max_month 范围内的最新有 ending_equity 的月度记录。"""
    accounts = db.rows(conn.execute(
        "SELECT id, name, currency, category, sort FROM trading_accounts ORDER BY sort"
    ))
    out: dict[str, dict] = {}
    for a in accounts:
        aid = a["id"]
        if max_month:
            row = db.one(conn.execute(
                "SELECT * FROM trading_monthly WHERE account_id=? AND month<=? AND ending_equity IS NOT NULL "
                "ORDER BY month DESC LIMIT 1",
                (aid, max_month),
            ))
        else:
            row = db.one(conn.execute(
                "SELECT * FROM trading_monthly WHERE account_id=? AND ending_equity IS NOT NULL "
                "ORDER BY month DESC LIMIT 1",
                (aid,),
            ))
        if row:
            row["breakdown"] = json.loads(row.get("breakdown_json") or "{}")
            row["metrics"] = json.loads(row.get("metrics_json") or "{}")
            out[aid] = {**a, "snapshot": row}
        else:
            # 兜底：若尚无 ending_equity，则回退到 <= max_month 范围内的最新持仓合计
            if max_month:
                h_asof = conn.execute(
                    "SELECT MAX(as_of) FROM trading_holdings WHERE account_id=? AND substr(as_of,1,7)<=?",
                    (aid, max_month),
                ).fetchone()
            else:
                h_asof = conn.execute(
                    "SELECT MAX(as_of) FROM trading_holdings WHERE account_id=?", (aid,)
                ).fetchone()
            as_of = h_asof[0] if h_asof and h_asof[0] else None
            if as_of:
                mv = conn.execute(
                    "SELECT SUM(market_value) FROM trading_holdings WHERE account_id=? AND as_of=?",
                    (aid, as_of),
                ).fetchone()[0] or 0.0
                if mv > 0:
                    out[aid] = {
                        **a,
                        "snapshot": {
                            "month": as_of[:7],
                            "currency": a["currency"],
                            "ending_equity": round(float(mv), 2),
                            "cash_balance": 0.0,
                            "invest_value": round(float(mv), 2),
                            "breakdown": {"持仓估算": round(float(mv), 2)},
                            "metrics": {},
                        },
                    }
    return out


_STABLE_SYMS = {"USDT", "USDC", "U", "USD1", "FDUSD", "BUSD", "TUSD", "DAI"}


def _split_trading_to_buckets_and_ccy(conn, acct: dict, rates: dict[str, float]) -> dict:
    """将一个交易账户的最新快照精准拆分为货币资金（活期/货基/稳定币）与金融资产（股票/基金/加密现货）。"""
    snap = acct["snapshot"]
    aid = acct["id"]
    ccy = (snap.get("currency") or acct["currency"] or "CNY").upper()
    eq = float(snap.get("ending_equity") or 0.0)
    bd = snap.get("breakdown") or {}

    cash_orig = snap.get("cash_balance")
    inv_orig = snap.get("invest_value")
    if cash_orig is None and inv_orig is None:
        cash_orig, inv_orig = 0.0, eq
    elif cash_orig is None:
        cash_orig = max(0.0, eq - float(inv_orig))
    elif inv_orig is None:
        inv_orig = max(0.0, eq - float(cash_orig))
    cash_orig, inv_orig = float(cash_orig), float(inv_orig)

    cash_sub, inv_sub = "可用资金", "持仓资产"
    if aid == "eastmoney":
        cash_sub, inv_sub = "可用资金/天天宝", "证券持仓"
    elif aid == "zabank":
        # 港元/外币活期、定期与货币基金均属货币资金；港股、美股属金融资产
        cash_sub, inv_sub = "存款与货基", "港美股"
        if bd:
            bd_cash = sum(float(v or 0.0) for k, v in bd.items() if any(t in k for t in ("活期", "定期", "货币基金", "存款")))
            bd_inv = sum(float(v or 0.0) for k, v in bd.items() if not any(t in k for t in ("活期", "定期", "货币基金", "存款")))
            if abs((bd_cash + bd_inv) - eq) < max(5.0, eq * 0.02):
                cash_orig, inv_orig = bd_cash, bd_inv
    elif aid in ("binance", "okx"):
        cash_sub, inv_sub = "稳定币/理财", "加密持仓"
        snap_m = snap.get("month")
        if snap_m:
            h_asof = conn.execute(
                "SELECT MAX(as_of) FROM trading_holdings WHERE account_id=? AND substr(as_of,1,7)<=?",
                (aid, snap_m),
            ).fetchone()
        else:
            h_asof = conn.execute(
                "SELECT MAX(as_of) FROM trading_holdings WHERE account_id=?", (aid,)
            ).fetchone()
        if h_asof and h_asof[0]:
            hrows = db.rows(conn.execute(
                "SELECT symbol, name, market_value FROM trading_holdings WHERE account_id=? AND as_of=?",
                (aid, h_asof[0]),
            ))
            h_tot = sum(float(r["market_value"] or 0.0) for r in hrows)
            if h_tot > 0 and abs(h_tot - eq) < max(50.0, eq * 0.05):
                st_val = sum(
                    float(r["market_value"] or 0.0)
                    for r in hrows
                    if (r["symbol"] or r["name"] or "").strip().upper() in _STABLE_SYMS
                )
                cash_orig = min(eq, round(st_val, 2))
                inv_orig = max(0.0, round(eq - cash_orig, 2))
    elif aid == "alipay_fund":
        cash_sub, inv_sub = "货币资金", "基金持仓"

    # 确保各分桶之和与账户总净值严格对平（避免 Options/Alpha 等未归类子钱包从净资产消失）
    if eq > 0 and abs((cash_orig + inv_orig) - eq) > 0.05:
        cash_orig = min(eq, max(0.0, cash_orig))
        inv_orig = max(0.0, eq - cash_orig)

    cash_cny = round(trading.to_cny(cash_orig, ccy, rates), 2)
    inv_cny = round(trading.to_cny(inv_orig, ccy, rates), 2)
    total_cny = round(trading.to_cny(eq, ccy, rates), 2)

    # 币种归属：Binance/OKX 归 CRYPTO；ZA Bank 若 breakdown 含美元/美股则拆分 HKD vs USD
    ccy_map: dict[str, float] = defaultdict(float)
    if aid in ("binance", "okx"):
        ccy_map["CRYPTO"] += total_cny
    elif aid == "zabank" and bd:
        usd_hkd = 0.0
        hkd_part = 0.0
        for k, v in bd.items():
            fv = float(v or 0.0)
            if any(tok in k for tok in ("美元", "美股", "USD")):
                usd_hkd += fv
            else:
                hkd_part += fv
        if abs((usd_hkd + hkd_part) - eq) < max(5.0, eq * 0.02):
            if usd_hkd > 0.01:
                ccy_map["USD"] += trading.to_cny(usd_hkd, "HKD", rates)
            if hkd_part > 0.01:
                ccy_map["HKD"] += trading.to_cny(hkd_part, "HKD", rates)
        else:
            ccy_map["HKD"] += total_cny
    else:
        ccy_map[ccy if ccy in CCY_LABELS else "CNY"] += total_cny

    return {
        "cash_orig": round(cash_orig, 2),
        "inv_orig": round(inv_orig, 2),
        "cash_cny": cash_cny,
        "inv_cny": inv_cny,
        "cash_sub": cash_sub,
        "inv_sub": inv_sub,
        "ccy_map": {k: round(v, 2) for k, v in ccy_map.items()},
    }


def _manual_snapshot_for_month(conn, month: str) -> tuple[list[dict], str | None]:
    """返回某月（或向前沿用最近已盘点月份）的手动资产/负债项列表与实际盘点月份（保留历史快照中已停用条目）。"""
    snap_month_row = conn.execute(
        "SELECT MAX(month) FROM asset_snapshots WHERE month <= ?", (month,)
    ).fetchone()
    snap_month = snap_month_row[0] if snap_month_row and snap_month_row[0] else None

    val_map: dict[int, float] = {}
    if snap_month:
        for r in conn.execute(
            "SELECT item_id, amount FROM asset_snapshots WHERE month=?", (snap_month,)
        ):
            val_map[r[0]] = float(r[1] or 0.0)

    present_ids = {iid for iid, amt in val_map.items() if abs(amt) > 0.005}
    all_items = db.rows(conn.execute(
        "SELECT id, name, bucket, currency, sort, active FROM asset_items ORDER BY sort, id"
    ))
    items = [it for it in all_items if it["active"] == 1 or it["id"] in present_ids]

    out = []
    for it in items:
        out.append({
            "id": it["id"],
            "name": it["name"],
            "bucket": it["bucket"],
            "bucket_label": BUCKET_LABELS.get(it["bucket"], it["bucket"]),
            "currency": it["currency"],
            "amount": round(val_map.get(it["id"], 0.0), 2),
        })
    return out, snap_month


def _available_years(conn) -> list[str]:
    ys = {r[0] for r in conn.execute("SELECT DISTINCT substr(date,1,4) FROM flows")}
    ys.update(r[0] for r in conn.execute("SELECT DISTINCT substr(month,1,4) FROM trading_monthly"))
    ys.update(r[0] for r in conn.execute("SELECT DISTINCT substr(as_of,1,4) FROM trading_holdings"))
    ys.update(r[0] for r in conn.execute("SELECT DISTINCT substr(month,1,4) FROM asset_snapshots"))
    ys.add(str(Date.today().year))
    return sorted(ys, reverse=True)


def _latest_year(conn) -> str:
    candidates = []
    for sql in (
        "SELECT MAX(substr(month,1,4)) FROM asset_snapshots",
        "SELECT MAX(substr(month,1,4)) FROM trading_monthly",
        "SELECT MAX(substr(as_of,1,4)) FROM trading_holdings",
        "SELECT MAX(substr(date,1,4)) FROM flows",
    ):
        r = conn.execute(sql).fetchone()
        if r and r[0]:
            candidates.append(r[0])
    return max(candidates) if candidates else str(Date.today().year)


def overview(conn, year: str | None = None) -> dict:
    """个人资产负债表总览：KPI + 月度净资产走势 + 按类别/币种分布 + 账户清单。"""
    rates = trading.get_fx_rates(conn)
    ys = _available_years(conn)
    y = year or _latest_year(conn)

    # 确定目标年度的基准月份（取该年最新有数据的月份）
    max_ym_candidates = []
    for sql in (
        "SELECT MAX(month) FROM asset_snapshots WHERE substr(month,1,4)=?",
        "SELECT MAX(month) FROM trading_monthly WHERE substr(month,1,4)=? AND ending_equity IS NOT NULL",
        "SELECT MAX(substr(as_of,1,7)) FROM trading_holdings WHERE substr(as_of,1,4)=?",
        "SELECT MAX(substr(date,1,7)) FROM flows WHERE substr(date,1,4)=?",
    ):
        r = conn.execute(sql, (y,)).fetchone()
        if r and r[0]:
            max_ym_candidates.append(r[0])
    as_of_month = max(max_ym_candidates) if max_ym_candidates else f"{y}-12"

    # 当前（基准月）全口径资产负债构成
    tr_latest = _latest_trading_as_of(conn, max_month=as_of_month)
    manual_items, manual_snap_month = _manual_snapshot_for_month(conn, as_of_month)

    bucket_totals = {k: 0.0 for k, _ in BUCKET_META}
    ccy_totals = {k: 0.0 for k, _ in CCY_META}
    accounts_list: list[dict] = []

    for aid, acct in tr_latest.items():
        snap = acct["snapshot"]
        sp = _split_trading_to_buckets_and_ccy(conn, acct, rates)
        bucket_totals["cash"] += sp["cash_cny"]
        bucket_totals["invest"] += sp["inv_cny"]
        for ck, cv in sp["ccy_map"].items():
            ccy_totals[ck] = ccy_totals.get(ck, 0.0) + cv

        has_both = sp["cash_cny"] >= 1.0 and sp["inv_cny"] >= 1.0
        if sp["cash_cny"] >= 1.0:
            accounts_list.append({
                "kind": "trading",
                "id": f"{aid}:cash",
                "name": f"{acct['name']} · {sp['cash_sub']}" if has_both else acct["name"],
                "bucket": "cash",
                "bucket_label": "货币资金",
                "currency": snap["currency"],
                "amount_orig": sp["cash_orig"],
                "amount_cny": sp["cash_cny"],
                "as_of": snap["month"],
            })
        if sp["inv_cny"] >= 1.0:
            accounts_list.append({
                "kind": "trading",
                "id": f"{aid}:invest",
                "name": f"{acct['name']} · {sp['inv_sub']}" if has_both else acct["name"],
                "bucket": "invest",
                "bucket_label": "金融资产",
                "currency": snap["currency"],
                "amount_orig": sp["inv_orig"],
                "amount_cny": sp["inv_cny"],
                "as_of": snap["month"],
            })

    for it in manual_items:
        amt_orig = float(it["amount"] or 0.0)
        amt_cny = round(trading.to_cny(amt_orig, it["currency"], rates), 2)
        b = it["bucket"]
        if b == "liability":
            bucket_totals["liability"] += abs(amt_cny)
            ccy_k = it["currency"] if it["currency"] in CCY_LABELS else "CNY"
            ccy_totals[ccy_k] = ccy_totals.get(ccy_k, 0.0) - abs(amt_cny)
        else:
            bucket_totals[b] = bucket_totals.get(b, 0.0) + amt_cny
            ccy_k = it["currency"] if it["currency"] in CCY_LABELS else "CNY"
            ccy_totals[ccy_k] = ccy_totals.get(ccy_k, 0.0) + amt_cny
        accounts_list.append({
            "kind": "manual",
            "id": it["id"],
            "name": it["name"],
            "bucket": b,
            "bucket_label": it["bucket_label"],
            "currency": it["currency"],
            "amount_orig": round(amt_orig, 2),
            "amount_cny": -abs(amt_cny) if b == "liability" else amt_cny,
            "as_of": manual_snap_month or "",
        })

    total_assets = round(bucket_totals["cash"] + bucket_totals["invest"] + bucket_totals["alt"], 2)
    total_liabilities = round(bucket_totals["liability"], 2)
    net_worth = round(total_assets - total_liabilities, 2)

    # 月度净资产走势（1..12 月）
    history = _history_snapshots(conn, y)
    # 找出当年每个有完整交易快照的月份（含仅持仓快照与显式空持仓日期，或有手动盘点月份）
    all_tr_rows = db.rows(conn.execute(
        "SELECT account_id, month, currency, ending_equity FROM trading_monthly "
        "WHERE ending_equity IS NOT NULL ORDER BY month"
    ))
    tr_by_acct: dict[str, list[tuple[str, str, float]]] = defaultdict(list)
    for r in all_tr_rows:
        tr_by_acct[r["account_id"]].append((r["month"], r["currency"], float(r["ending_equity"])))
    for r in conn.execute("SELECT DISTINCT account_id, substr(as_of,1,7) FROM trading_holdings"):
        aid, hm = r[0], r[1]
        if hm and not any(rm == hm for rm, _, _ in tr_by_acct[aid]):
            tr_by_acct[aid].append((hm, "", 0.0))
    for aid in tr_by_acct:
        tr_by_acct[aid].sort(key=lambda x: x[0])
    eq_accts = sorted(tr_by_acct.keys())
    first_tr_m = {aid: tr_by_acct[aid][0][0] for aid in eq_accts}

    manual_months = {
        r[0] for r in conn.execute(
            "SELECT DISTINCT month FROM asset_snapshots WHERE substr(month,1,4)=?", (y,)
        )
    }

    trend = []
    for m in range(1, 13):
        ym = f"{y}-{m:02d}"
        has_full_tr = bool(eq_accts) and all(first_tr_m[aid] <= ym for aid in eq_accts)
        has_exact_tr = any(
            any(rm == ym for rm, _, _ in tr_by_acct[aid])
            for aid in eq_accts
        )
        if ym in manual_months or (has_full_tr and has_exact_tr and ym not in history):
            lv = _compute_live_month_breakdown(conn, ym, rates)
            trend.append({
                "month": ym,
                "m": m,
                "assets": lv["assets"],
                "liabilities": lv["liabilities"],
                "net_worth": lv["net_worth"],
                "bucket": lv["bucket"],
                "currency": lv["currency"],
                "platform": lv["platform"],
                "source": "live",
            })
        elif ym in history:
            hs = history[ym]
            trend.append({
                "month": ym,
                "m": m,
                "assets": hs["assets"],
                "liabilities": hs["liabilities"],
                "net_worth": hs["net_worth"],
                "bucket": hs["bucket"],
                "currency": hs["currency"],
                "platform": hs["platform"],
                "source": "history",
            })
        else:
            trend.append({
                "month": ym,
                "m": m,
                "assets": None,
                "liabilities": None,
                "net_worth": None,
                "bucket": {},
                "currency": {},
                "platform": {},
                "source": None,
            })

    valid_pts = [p for p in trend if p["net_worth"] is not None]
    ytd_delta = None
    ytd_pct = None
    prev_delta = None
    prev_month = None
    baseline_nw = None
    baseline_month = None

    # 优先用上年末（< YYYY-01）最新净资产作为本年「年内变化」期初基线（如 2027 年以 2026-12 为基线）
    prev_year = str(int(y) - 1)
    prev_ym_candidates = []
    for sql in (
        "SELECT MAX(month) FROM asset_snapshots WHERE substr(month,1,4)=?",
        "SELECT MAX(month) FROM balance_history WHERE substr(month,1,4)=?",
        "SELECT MAX(month) FROM trading_monthly WHERE substr(month,1,4)=? AND ending_equity IS NOT NULL",
    ):
        try:
            r = conn.execute(sql, (prev_year,)).fetchone()
            if r and r[0]:
                prev_ym_candidates.append(r[0])
        except Exception:
            pass
    if prev_ym_candidates:
        pym = max(prev_ym_candidates)
        prev_hist = _history_snapshots(conn, prev_year)
        if pym in prev_hist and pym not in {
            r[0] for r in conn.execute("SELECT DISTINCT month FROM asset_snapshots WHERE substr(month,1,4)=?", (prev_year,))
        }:
            baseline_nw = prev_hist[pym]["net_worth"]
            baseline_month = pym
        else:
            lv_prev = _compute_live_month_breakdown(conn, pym, rates)
            if lv_prev["net_worth"] > 0.01:
                baseline_nw = lv_prev["net_worth"]
                baseline_month = pym

    if valid_pts:
        last_nw = valid_pts[-1]["net_worth"]
        if baseline_nw is not None and baseline_nw > 1:
            ytd_delta = round(last_nw - baseline_nw, 2)
            ytd_pct = round(ytd_delta / baseline_nw, 4)
        elif len(valid_pts) >= 2:
            first_nw = valid_pts[0]["net_worth"]
            ytd_delta = round(last_nw - first_nw, 2)
            ytd_pct = round(ytd_delta / first_nw, 4) if first_nw > 1 else None
            baseline_month = valid_pts[0]["month"]
        if len(valid_pts) >= 2:
            prev_nw = valid_pts[-2]["net_worth"]
            prev_month = valid_pts[-2]["month"]
            prev_delta = round(last_nw - prev_nw, 2)
        elif baseline_nw is not None:
            prev_month = baseline_month
            prev_delta = round(last_nw - baseline_nw, 2)

    by_bucket = []
    for bk, label in BUCKET_META:
        amt = round(bucket_totals.get(bk, 0.0), 2)
        if bk in ("liability", "alt"):
            if amt > 0.01:
                by_bucket.append({"id": bk, "name": label, "amount": amt, "share": round(amt / total_assets, 4) if total_assets > 0 else 0.0})
        else:
            by_bucket.append({"id": bk, "name": label, "amount": amt, "share": round(amt / total_assets, 4) if total_assets > 0 else 0.0})

    by_currency = []
    pos_ccy_sum = sum(max(0.0, v) for v in ccy_totals.values())
    for ck, label in CCY_META:
        amt = round(ccy_totals.get(ck, 0.0), 2)
        if abs(amt) > 0.01:
            by_currency.append({
                "id": ck,
                "name": label,
                "amount": amt,
                "share": round(max(0.0, amt) / pos_ccy_sum, 4) if pos_ccy_sum > 0 else 0.0,
            })
    by_currency.sort(key=lambda x: -x["amount"])

    accounts_list.sort(key=lambda x: (0 if x["kind"] == "trading" else 1, -abs(x["amount_cny"])))

    has_any = total_assets > 0.01 or len(valid_pts) > 0
    return {
        "empty": not has_any,
        "year": y,
        "years": ys,
        "as_of_month": as_of_month,
        "manual_snap_month": manual_snap_month,
        "fx_rates": rates,
        "summary": {
            "total_assets": total_assets,
            "total_liabilities": total_liabilities,
            "net_worth": net_worth,
            "ytd_delta": ytd_delta,
            "ytd_pct": ytd_pct,
            "prev_delta": prev_delta,
            "prev_month": prev_month,
            "first_month": valid_pts[0]["month"] if valid_pts else None,
        },
        "trend": trend,
        "by_bucket": by_bucket,
        "by_currency": by_currency,
        "accounts": accounts_list,
    }


def get_snapshot(conn, month: str) -> dict:
    """获取某月的资产盘点表单（手动非交易项 + 交易账户只读汇总 + 上月引用）。"""
    rates = trading.get_fx_rates(conn)
    cur_rows = {
        r[0]: float(r[1] or 0.0)
        for r in conn.execute("SELECT item_id, amount FROM asset_snapshots WHERE month=?", (month,))
    }
    has_cur = len(cur_rows) > 0
    all_items = db.rows(conn.execute(
        "SELECT id, name, bucket, currency, sort, active FROM asset_items ORDER BY sort, id"
    ))
    items = [it for it in all_items if it["active"] == 1 or it["id"] in cur_rows]

    prev_m_row = conn.execute(
        "SELECT MAX(month) FROM asset_snapshots WHERE month < ?", (month,)
    ).fetchone()
    prev_m = prev_m_row[0] if prev_m_row and prev_m_row[0] else None
    prev_rows = {}
    if prev_m:
        prev_rows = {
            r[0]: float(r[1] or 0.0)
            for r in conn.execute("SELECT item_id, amount FROM asset_snapshots WHERE month=?", (prev_m,))
        }

    tr_latest = _latest_trading_as_of(conn, max_month=month)
    tr_summary = []
    tr_total_cny = 0.0
    for aid, acct in tr_latest.items():
        snap = acct["snapshot"]
        eq_orig = float(snap.get("ending_equity") or 0.0)
        eq_cny = round(trading.to_cny(eq_orig, snap["currency"], rates), 2)
        tr_total_cny += eq_cny
        tr_summary.append({
            "id": aid,
            "name": acct["name"],
            "currency": snap["currency"],
            "amount_orig": round(eq_orig, 2),
            "amount_cny": eq_cny,
            "as_of": snap["month"],
        })

    out_items = []
    for it in items:
        out_items.append({
            "id": it["id"],
            "name": it["name"],
            "bucket": it["bucket"],
            "bucket_label": BUCKET_LABELS.get(it["bucket"], it["bucket"]),
            "currency": it["currency"],
            "amount": round(cur_rows[it["id"]], 2) if it["id"] in cur_rows else None,
        })

    prev_payload = None
    if prev_m:
        prev_payload = {
            "month": prev_m,
            "items": [
                {
                    "id": it["id"],
                    "name": it["name"],
                    "bucket": it["bucket"],
                    "currency": it["currency"],
                    "amount": round(prev_rows.get(it["id"], 0.0), 2),
                }
                for it in items
            ],
        }

    return {
        "month": month,
        "has_saved": has_cur,
        "buckets": [{"id": k, "label": v} for k, v in BUCKET_META],
        "items": out_items,
        "trading_accounts": tr_summary,
        "trading_total_cny": round(tr_total_cny, 2),
        "fx_rates": rates,
        "prev": prev_payload,
    }


def save_snapshot(conn, month: str, items: list[dict]) -> dict:
    """幂等保存某月的非交易资产与负债盘点快照（支持新增/重命名/停用条目）。"""
    ts = db.now()
    valid_buckets = set(BUCKET_LABELS.keys())
    with db.lock():
        all_existing = {r[0] for r in conn.execute("SELECT id FROM asset_items")}
        active_ids = {r[0] for r in conn.execute("SELECT id FROM asset_items WHERE active=1")}
        latest_snap_row = conn.execute("SELECT MAX(month) FROM asset_snapshots").fetchone()
        latest_snap = latest_snap_row[0] if latest_snap_row and latest_snap_row[0] else ""
        kept_ids = set()
        conn.execute("DELETE FROM asset_snapshots WHERE month=?", (month,))

        for idx, it in enumerate(items or []):
            name = (it.get("name") or "").strip()
            if not name:
                continue
            bucket = (it.get("bucket") or "cash").strip()
            if bucket not in valid_buckets:
                bucket = "cash"
            ccy = (it.get("currency") or "CNY").strip().upper()
            if ccy not in ("CNY", "HKD", "USD"):
                ccy = "CNY"
            try:
                amt = round(abs(float(it.get("amount") or 0.0)), 2)
            except (TypeError, ValueError):
                amt = 0.0

            item_id = it.get("id")
            if item_id and int(item_id) in all_existing:
                item_id = int(item_id)
                conn.execute(
                    "UPDATE asset_items SET name=?, bucket=?, currency=?, sort=? WHERE id=?",
                    (name, bucket, ccy, idx + 1, item_id),
                )
            else:
                cur = conn.execute(
                    "INSERT INTO asset_items(name, bucket, currency, sort, active) VALUES (?,?,?,?,1)",
                    (name, bucket, ccy, idx + 1),
                )
                item_id = cur.lastrowid
            kept_ids.add(item_id)
            conn.execute(
                "INSERT OR REPLACE INTO asset_snapshots(month, item_id, amount, updated) VALUES (?,?,?,?)",
                (month, item_id, amt, ts),
            )

        # 仅在保存最新（或未来）月份盘点时，将未保留的活跃条目软停用（不影响历史月份快照）
        if not latest_snap or month >= latest_snap:
            for old_id in active_ids - kept_ids:
                conn.execute("UPDATE asset_items SET active=0 WHERE id=?", (old_id,))

        conn.commit()
    return overview(conn, month[:4])
