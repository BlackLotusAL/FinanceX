"""交易账户聚合服务：
- 单平台详情全程保持原币种展示，不做冗余折算
- 仅在跨平台总览汇总层与桑基图调用处，按实时参考汇率折算一次人民币
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import date as Date

from ..storage import db

_FX_TTL_SECONDS = 6 * 3600
_fx_mem_cache: dict = {"ts": 0.0, "rates": None}


def _fetch_live_fx() -> dict[str, float] | None:
    """从免密公共汇率接口实时获取 USD/HKD 对 CNY 汇率（纯标准库，超时快速回退）。"""
    if os.environ.get("FINANCEX_OFFLINE") == "1" or "unittest" in sys.modules:
        return None
    endpoints = [
        ("https://open.er-api.com/v6/latest/USD", "er"),
        ("https://api.frankfurter.dev/v1/latest?base=USD&symbols=CNY,HKD", "ff"),
    ]
    for url, kind in endpoints:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "FinanceX/2.0"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            rates = data.get("rates") or {}
            cny = float(rates.get("CNY") or 0)
            hkd = float(rates.get("HKD") or 0)
            if cny > 0 and hkd > 0:
                return {
                    "CNY": 1.0,
                    "USD": round(cny, 4),
                    "HKD": round(cny / hkd, 4),
                }
        except Exception:
            continue
    return None


def get_fx_rates(conn, allow_live: bool = True) -> dict[str, float]:
    r = conn.execute("SELECT value FROM meta WHERE key='fx_rates'").fetchone()
    rates = dict(db.DEFAULT_FX_RATES)
    meta_obj = {}
    if r and r[0]:
        try:
            loaded = json.loads(r[0])
            meta_obj = loaded if isinstance(loaded, dict) else {}
            for k in ("USD", "HKD", "CNY"):
                if k in meta_obj and float(meta_obj[k]) > 0:
                    rates[k] = round(float(meta_obj[k]), 4)
        except Exception:
            pass
    rates["CNY"] = 1.0

    # 自动实时获取汇率（6 小时缓存，离线或单测自动沿用本地缓存/默认值）
    now_ts = time.time()
    cached_ts = float(meta_obj.get("_live_ts") or 0.0)
    if allow_live and not meta_obj.get("_manual"):
        if _fx_mem_cache["rates"] and (now_ts - _fx_mem_cache["ts"]) < _FX_TTL_SECONDS:
            return dict(_fx_mem_cache["rates"])
        if (now_ts - cached_ts) >= _FX_TTL_SECONDS:
            live = _fetch_live_fx()
            if live:
                _fx_mem_cache["rates"] = dict(live)
                _fx_mem_cache["ts"] = now_ts
                to_store = {**live, "_live_ts": now_ts}
                try:
                    with db.lock():
                        conn.execute(
                            "INSERT OR REPLACE INTO meta(key, value) VALUES ('fx_rates', ?)",
                            (json.dumps(to_store, ensure_ascii=False),),
                        )
                        conn.commit()
                except Exception:
                    pass
                return live
            # 联网失败则短暂冷却 5 分钟，避免每次请求阻塞
            _fx_mem_cache["rates"] = dict(rates)
            _fx_mem_cache["ts"] = now_ts - _FX_TTL_SECONDS + 300
    return rates


def to_cny(amount: float | None, currency: str, rates: dict[str, float]) -> float:
    if amount is None:
        return 0.0
    return amount * rates.get((currency or "CNY").upper(), 1.0)


def trading_years(conn) -> list[str]:
    ys = {r[0] for r in conn.execute("SELECT DISTINCT substr(month,1,4) FROM trading_monthly")}
    ys.add(str(Date.today().year))
    return sorted(ys, reverse=True)


def latest_trading_year(conn) -> str:
    r = conn.execute("SELECT MAX(substr(month,1,4)) FROM trading_monthly").fetchone()
    return r[0] if (r and r[0]) else str(Date.today().year)


def period_net_inflows_cny(conn, month: str | None = None, year: str | None = None) -> list[dict]:
    """返回指定单月或整年各交易渠道折算人民币后的净入金（已自动抵消 OKX↔Binance 跨所互转）。

    供「总览」桑基图实时折算使用。
    """
    rates = get_fx_rates(conn)
    if month:
        rows = db.rows(conn.execute(
            "SELECT m.*, a.name AS acct_name FROM trading_monthly m "
            "JOIN trading_accounts a ON a.id = m.account_id WHERE m.month = ?",
            (month,),
        ))
    else:
        y = year or latest_trading_year(conn)
        rows = db.rows(conn.execute(
            "SELECT m.*, a.name AS acct_name FROM trading_monthly m "
            "JOIN trading_accounts a ON a.id = m.account_id WHERE substr(m.month,1,4) = ?",
            (y,),
        ))

    by_group: dict[str, dict] = {}
    for r in rows:
        aid = r["account_id"]
        metrics = json.loads(r.get("metrics_json") or "{}")
        net_orig = float(r["net_inflow"] or 0.0)
        # 跨所互转抵消：币安/OKX 合并为「加密账户」口径
        if aid in ("binance", "okx"):
            int_in = float(metrics.get("internal_in_usd", 0.0))
            int_out = float(metrics.get("internal_out_usd", 0.0))
            adj_orig = net_orig - int_in + int_out
            gkey = "crypto"
            gname = "加密账户 (Binance/OKX)"
        else:
            adj_orig = net_orig
            gkey = aid
            gname = r["acct_name"]

        amt_cny = to_cny(adj_orig, r["currency"], rates)
        ent = by_group.setdefault(gkey, {"id": gkey, "name": gname, "net_inflow_cny": 0.0})
        ent["net_inflow_cny"] += amt_cny

    out = []
    for ent in by_group.values():
        ent["net_inflow_cny"] = round(ent["net_inflow_cny"], 2)
        if abs(ent["net_inflow_cny"]) >= 1.0:
            out.append(ent)
    return sorted(out, key=lambda x: -x["net_inflow_cny"])


def trading_overview(conn, year: str | None = None) -> dict:
    """交易账户完整视图：
    - 顶层跨平台 KPI、资产趋势、平台占比：实时按 fx_rates 统一折算一次 CNY
    - 各平台详情卡片（monthly / holdings / breakdown / health）：全程原币种
    """
    rates = get_fx_rates(conn)
    ys = trading_years(conn)
    y = year or latest_trading_year(conn)

    accounts = db.rows(conn.execute(
        "SELECT id, name, currency, category, sort FROM trading_accounts ORDER BY sort"
    ))
    all_monthly = db.rows(conn.execute(
        "SELECT * FROM trading_monthly ORDER BY account_id, month"
    ))
    all_holdings = db.rows(conn.execute(
        "SELECT * FROM trading_holdings ORDER BY account_id, as_of DESC, market_value DESC"
    ))

    m_by_acct = defaultdict(list)
    for r in all_monthly:
        r["breakdown"] = json.loads(r.get("breakdown_json") or "{}")
        r["metrics"] = json.loads(r.get("metrics_json") or "{}")
        m_by_acct[r["account_id"]].append(r)

    # 每个平台只保留最新 as_of 日期的持仓快照
    h_by_acct = defaultdict(list)
    latest_asof: dict[str, str] = {}
    for h in all_holdings:
        aid = h["account_id"]
        if aid not in latest_asof:
            latest_asof[aid] = h["as_of"]
        if h["as_of"] == latest_asof[aid]:
            h["extra"] = json.loads(h.get("extra_json") or "{}")
            h_by_acct[aid].append(h)

    # 组织单平台数据（原币种）+ 实时汇总跨平台总览（CNY）
    acct_cards = []
    allocation = []
    total_equity_cny = 0.0
    annual_net_inflow_cny = 0.0
    annual_pnl_cny = 0.0
    annual_yield_cny = 0.0
    annual_fees_cny = 0.0
    annual_funding_cny = 0.0
    has_any_data = len(all_monthly) > 0 or len(all_holdings) > 0

    # 按月收集各平台原币种实时折算汇总（供总览趋势图）
    m_inflow_cny = defaultdict(float)
    m_pnl_yield_cny = defaultdict(float)
    m_acct_eq: dict[str, dict[str, float]] = defaultdict(dict)  # acct -> {ym: eq_orig}

    for a in accounts:
        aid = a["id"]
        ccy = a["currency"]
        mlist_all = m_by_acct[aid]
        mlist_y = [m for m in mlist_all if m["month"].startswith(f"{y}-")]
        hlist = h_by_acct[aid]

        # 最新期末总资产（原币）
        eq_rows = [m for m in mlist_all if m["ending_equity"] is not None]
        latest_eq = eq_rows[-1]["ending_equity"] if eq_rows else None
        latest_eq_month = eq_rows[-1]["month"] if eq_rows else None
        latest_breakdown = eq_rows[-1]["breakdown"] if eq_rows else {}
        latest_cash = eq_rows[-1]["cash_balance"] if eq_rows else None
        latest_invest = eq_rows[-1]["invest_value"] if eq_rows else None
        eq_note = ""

        # 蚂蚁基金无期末净值快照时，用最新持仓累计净投入作为参考估值
        if latest_eq is None and hlist:
            latest_eq = round(sum(h["market_value"] for h in hlist), 2)
            latest_eq_month = latest_asof.get(aid, "")[:7]
            eq_note = "按累计净投入估算"

        for m in mlist_all:
            if m["ending_equity"] is not None:
                m_acct_eq[aid][m["month"]] = m["ending_equity"]

        # 当年单平台汇总（原币种）
        dep_y = round(sum(m["deposit"] for m in mlist_y), 2)
        wd_y = round(sum(m["withdraw"] for m in mlist_y), 2)
        net_y = round(sum(m["net_inflow"] for m in mlist_y), 2)
        pnl_y = round(sum(m["realized_pnl"] for m in mlist_y), 2)
        yld_y = round(sum(m["yield_income"] for m in mlist_y), 2)
        fee_y = round(sum(m["fees"] for m in mlist_y), 2)
        fnd_y = round(sum(m["funding_fee"] for m in mlist_y), 2)
        cnt_y = sum(m["trade_count"] for m in mlist_y)
        vol_y = round(sum(m["trade_volume"] for m in mlist_y), 2)

        int_in_y = round(sum(float(m["metrics"].get("internal_in_usd", 0.0)) for m in mlist_y), 2)
        int_out_y = round(sum(float(m["metrics"].get("internal_out_usd", 0.0)) for m in mlist_y), 2)

        # 合约健康度统计（Binance / OKX）
        health = None
        if aid == "okx":
            pos_closed = sum(int(m["metrics"].get("pos_closed", 0)) for m in mlist_y)
            pos_wins = sum(int(m["metrics"].get("pos_wins", 0)) for m in mlist_y)
            pos_liqs = sum(int(m["metrics"].get("pos_liquidations", 0)) for m in mlist_y)
            if pos_closed or abs(pnl_y) > 0 or abs(fnd_y) > 0:
                health = {
                    "pos_closed": pos_closed,
                    "pos_wins": pos_wins,
                    "win_rate": round(pos_wins / pos_closed, 4) if pos_closed else None,
                    "liquidations": pos_liqs,
                    "funding_net": fnd_y,
                    "internal_out": int_out_y,
                    "internal_in": int_in_y,
                }
        elif aid == "binance":
            f_fills = sum(int(m["metrics"].get("futures_closed_fills", 0)) for m in mlist_y)
            f_wins = sum(int(m["metrics"].get("futures_win_fills", 0)) for m in mlist_y)
            f_trades = sum(int(m["metrics"].get("futures_trades", 0)) for m in mlist_y)
            s_trades = sum(int(m["metrics"].get("spot_trades", 0)) for m in mlist_y)
            if f_trades or s_trades or abs(pnl_y) > 0:
                health = {
                    "spot_trades": s_trades,
                    "futures_trades": f_trades,
                    "futures_win_rate": round(f_wins / f_fills, 4) if f_fills else None,
                    "funding_net": fnd_y,
                    "internal_in": int_in_y,
                    "internal_out": int_out_y,
                }

        # 跨平台总览折算（仅在此处实时折算 CNY）
        eq_cny = round(to_cny(latest_eq, ccy, rates), 2) if latest_eq is not None else 0.0
        total_equity_cny += eq_cny
        if eq_cny > 0:
            allocation.append({
                "account_id": aid,
                "name": a["name"],
                "currency": ccy,
                "equity_orig": latest_eq,
                "equity_cny": eq_cny,
                "note": eq_note,
            })

        # 净入金汇总（自动扣除跨所互转避免重复）
        ext_net_y = net_y - int_in_y + int_out_y if aid in ("binance", "okx") else net_y
        annual_net_inflow_cny += to_cny(ext_net_y, ccy, rates)
        annual_pnl_cny += to_cny(pnl_y, ccy, rates)
        annual_yield_cny += to_cny(yld_y, ccy, rates)
        annual_fees_cny += to_cny(fee_y, ccy, rates)
        annual_funding_cny += to_cny(fnd_y, ccy, rates)

        for m in mlist_y:
            ym = m["month"]
            mi_in = float(m["metrics"].get("internal_in_usd", 0.0))
            mi_out = float(m["metrics"].get("internal_out_usd", 0.0))
            m_ext_net = m["net_inflow"] - mi_in + mi_out if aid in ("binance", "okx") else m["net_inflow"]
            m_inflow_cny[ym] += to_cny(m_ext_net, ccy, rates)
            m_pnl_yield_cny[ym] += to_cny(m["realized_pnl"] + m["yield_income"] + m["funding_fee"] - m["fees"], ccy, rates)

        # 持仓总浮盈亏（如有，如东方财富）
        upnl_vals = [h["unrealized_pnl"] for h in hlist if h["unrealized_pnl"] is not None]
        total_upnl = round(sum(upnl_vals), 2) if upnl_vals else None

        acct_cards.append({
            **a,
            "has_data": bool(mlist_all or hlist),
            "latest_equity": latest_eq,
            "latest_equity_month": latest_eq_month,
            "equity_note": eq_note,
            "cash_balance": latest_cash,
            "invest_value": latest_invest,
            "breakdown": latest_breakdown,
            "as_of": latest_asof.get(aid, ""),
            "total_unrealized_pnl": total_upnl,
            "health": health,
            "year_totals": {
                "deposit": dep_y,
                "withdraw": wd_y,
                "net_inflow": net_y,
                "realized_pnl": pnl_y,
                "yield_income": yld_y,
                "fees": fee_y,
                "funding_fee": fnd_y,
                "trade_count": cnt_y,
                "trade_volume": vol_y,
                "internal_in": int_in_y,
                "internal_out": int_out_y,
            },
            "monthly": [
                {
                    "month": m["month"],
                    "deposit": m["deposit"],
                    "withdraw": m["withdraw"],
                    "net_inflow": m["net_inflow"],
                    "realized_pnl": m["realized_pnl"],
                    "yield_income": m["yield_income"],
                    "fees": m["fees"],
                    "funding_fee": m["funding_fee"],
                    "trade_count": m["trade_count"],
                    "trade_volume": m["trade_volume"],
                    "ending_equity": m["ending_equity"],
                    "cash_balance": m["cash_balance"],
                    "invest_value": m["invest_value"],
                }
                for m in mlist_y
            ],
            "holdings": [
                {
                    "asset_class": h["asset_class"],
                    "symbol": h["symbol"],
                    "name": h["name"],
                    "quantity": h["quantity"],
                    "currency": h["currency"],
                    "price": h["price"],
                    "cost_price": h["cost_price"],
                    "market_value": h["market_value"],
                    "unrealized_pnl": h["unrealized_pnl"],
                    "extra": h["extra"],
                }
                for h in hlist
            ],
        })

    # 平台占比份额
    allocation.sort(key=lambda x: -x["equity_cny"])
    for item in allocation:
        item["share"] = (item["equity_cny"] / total_equity_cny) if total_equity_cny > 0 else 0.0

    # 年度 1–12 月总览净值与净入金曲线（全平台账单实时折算）
    monthly_series = []
    acct_ccy_map = {a["id"]: a["currency"] for a in accounts}
    # 找出所有拥有期末净值快照的平台，避免部分平台缺少中间月快照导致总净值曲线出现伪断崖
    eq_accts = [aid for aid in acct_ccy_map if m_acct_eq.get(aid)]
    for m_idx in range(1, 13):
        ym = f"{y}-{m_idx:02d}"
        eq_val = None
        eq_src = ""
        if eq_accts:
            has_update = any(ym in m_acct_eq[aid] for aid in eq_accts)
            all_covered = all(any(k <= ym for k in m_acct_eq[aid]) for aid in eq_accts)
            if has_update and all_covered:
                s_cny = 0.0
                for aid in acct_ccy_map:
                    avail = [k for k in m_acct_eq[aid] if k <= ym]
                    if avail:
                        s_cny += to_cny(m_acct_eq[aid][max(avail)], acct_ccy_map[aid], rates)
                    elif aid == "alipay_fund" and h_by_acct[aid] and latest_asof.get(aid, "")[:7] <= ym:
                        s_cny += sum(h["market_value"] for h in h_by_acct[aid])
                if s_cny > 0:
                    eq_val = round(s_cny, 2)
                    eq_src = "全平台账单实时折算"

        monthly_series.append({
            "month": ym,
            "m": m_idx,
            "equity_cny": eq_val,
            "equity_source": eq_src,
            "net_inflow_cny": round(m_inflow_cny.get(ym, 0.0), 2),
            "net_return_cny": round(m_pnl_yield_cny.get(ym, 0.0), 2),
        })

    return {
        "empty": not has_any_data,
        "year": y,
        "years": ys,
        "fx_rates": rates,
        "summary": {
            "total_equity_cny": round(total_equity_cny, 2),
            "net_inflow_cny": round(annual_net_inflow_cny, 2),
            "realized_pnl_cny": round(annual_pnl_cny, 2),
            "yield_income_cny": round(annual_yield_cny, 2),
            "total_return_cny": round(annual_pnl_cny + annual_yield_cny + annual_funding_cny, 2),
            "fees_cny": round(annual_fees_cny, 2),
            "funding_fee_cny": round(annual_funding_cny, 2),
        },
        "allocation": allocation,
        "monthly_series": monthly_series,
        "accounts": acct_cards,
    }
