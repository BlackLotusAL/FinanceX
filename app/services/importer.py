"""统一多渠道账单导入预览与入账：
- 自动内容嗅探（CSV / XLSX / PDF，含加密 PDF 密码解锁）
- 支持拖拽/选择多文件或文件夹上传
- 信用卡 ↔ 支付宝/微信 双向交叉验证去重
- 日常收支流水 + 5 大交易账户月度聚合/持仓快照原子入账
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta

from ..storage import backup, db
from . import ledger, parsers, pdf_reader, trading_parsers


_KEYWORD_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("在线订阅", (
        "CHATGPT", "CLAUDE", "ANTHROPIC", "GOOGLE ONE", "OPENAI", "CURSOR", "GITHUB",
        "NETFLIX", "SPOTIFY", "APPLE.COM/BILL", "月之暗面", "知乎", "云峰宇",
        "蜗牛睡眠", "会员服务", "月会员", "年费会员", "超级会员", "服务器",
    )),
    ("医疗健康", (
        "医院", "大药房", "药房", "药店", "诊所", "门诊", "体检", "牙科", "医用",
    )),
    ("交通出行", (
        "滴滴", "嘀嘀", "高德打车", "深圳通", "地铁", "公交", "高速公路", "高速收费",
        "12306", "铁路", "航空", "机场", "打车", "快车", "出行", "停车", "充电桩", "加油站",
    )),
    ("住房通信", (
        "中国移动", "中国联通", "中国电信", "话费", "宽带", "房租", "物业", "水电", "燃气", "冠寓",
    )),
    ("餐饮食品", (
        "美团APP", "美团月付", "美团深圳象鲜", "美团北京三快", "美团支付退款", "神券包",
        "外卖", "餐饮", "餐厅", "饭店", "烤肉", "火锅", "烤鱼", "牛肉面", "粿条", "烧腊",
        "炸鸡", "寿司", "云饺", "汉堡", "肯德基", "麦当劳", "必胜客", "德克士",
        "星巴克", "瑞幸", "喜茶", "奈雪", "霸王茶姬", "茶餐厅", "小吃", "快餐",
        "大米先生", "老乡鸡", "老碗会", "遇见小面", "沙县", "包子", "粉面", "曲奇",
    )),
    ("日用购物", (
        "美宜佳", "7ELEVEN", "7-ELEVEN", "全家", "罗森", "便利店", "超市",
        "优衣库", "拼多多", "山姆", "盒马", "沃尔玛", "屈臣氏", "家纺",
        "抽纸", "洗脸巾", "牙刷", "牙线", "沐浴露", "袜子", "手套", "手办", "海澜之家",
    )),
    ("其他消费", (
        "电影", "影城", "影院", "怪兽充电", "街电", "充电宝", "财政厅", "顺丰", "快递", "理发",
    )),
]


def _keyword_prefill(conn, merchant: str, description: str, typ: str):
    if typ != "expense":
        return None
    hay = f"{merchant or ''} {description or ''}".upper()
    if not hay.strip():
        return None
    cats = {
        r["name"]: r["id"]
        for r in conn.execute("SELECT id, name FROM categories WHERE grp IN ('consume', 'deduct')")
    }
    # 兼容用户可能把「在线订阅」改名为「线上消费」或反之
    for cat_name, keywords in _KEYWORD_RULES:
        cid = cats.get(cat_name)
        if cid is None and cat_name == "在线订阅":
            cid = cats.get("线上消费")
        if cid is None:
            continue
        if any(kw.upper() in hay for kw in keywords):
            return {"type": "expense", "category_id": cid}
    return None


def prefill(conn, merchant: str, description: str = "", typ: str = "expense"):
    """两级智能分类预填：1) 历史已分类同商户优先；2) 内置高频关键词规则兜底。"""
    if merchant:
        r = conn.execute(
            "SELECT type, category_id FROM flows WHERE merchant = ? AND category_id IS NOT NULL "
            "ORDER BY date DESC, id DESC LIMIT 1",
            (merchant,),
        ).fetchone()
        if r:
            return dict(r)
    return _keyword_prefill(conn, merchant, description, typ)


def _normalize_passwords(passwords) -> list[str]:
    if not passwords:
        return []
    if isinstance(passwords, str):
        return [p.strip() for p in passwords.replace("，", ",").split(",") if p.strip()]
    return [str(p).strip() for p in passwords if str(p).strip()]


def preview(conn, files, passwords=None):
    """兼容原有 base64 上传预览接口，并支持多渠道 + PDF 解密密码。"""
    raw_files = []
    for f in files:
        name = f.get("name", "未命名")
        try:
            data = base64.b64decode(f["data"])
        except Exception as e:
            raw_files.append((name, None, f"文件解码失败：{e}"))
            continue
        raw_files.append((name, data, None))
    return _preview_raw(conn, raw_files, _normalize_passwords(passwords))


def _preview_raw(conn, raw_files: list[tuple[str, bytes | None, str | None]], passwords: list[str]):
    out_files, flow_rows, trading_items, errors, locked_files = [], [], [], [], []
    seen_trading_hashes: set[str] = set()

    for name, data, pre_err in raw_files:
        if pre_err is not None or data is None:
            errors.append({"file": name, "error": pre_err or "空文件"})
            continue
        try:
            parsed = trading_parsers.sniff_and_parse(name, data, passwords=passwords)
        except pdf_reader.PdfPasswordError as e:
            locked_files.append({"file": name, "error": str(e)})
            continue
        except (parsers.ParseError, pdf_reader.PdfError) as e:
            errors.append({"file": name, "error": str(e)})
            continue
        except Exception as e:
            errors.append({"file": name, "error": f"解析失败：{e}"})
            continue

        kind = parsed["kind"]
        enc = parsed.get("encoding", "")
        if parsed["domain"] == "flow":
            p_rows = parsed["rows"]
            out_files.append({
                "name": name,
                "source": kind,
                "domain": "flow",
                "label": trading_parsers.FILE_KIND_LABELS.get(kind, kind),
                "count": len(p_rows),
                "encoding": enc,
            })
            for r in p_rows:
                r["file"] = name
                flow_rows.append(r)
        else:
            fhash = hashlib.sha256(data).hexdigest()
            tr = dict(parsed["trading"])
            tr["kind"] = kind
            m_cnt = len(tr.get("monthly", {}))
            h_cnt = len(tr.get("holdings", []))
            is_dup_file = fhash in seen_trading_hashes
            seen_trading_hashes.add(fhash)
            out_files.append({
                "name": name,
                "source": tr["account_id"],
                "kind": kind,
                "domain": "trading",
                "label": trading_parsers.FILE_KIND_LABELS.get(kind, kind),
                "count": 0 if is_dup_file else m_cnt,
                "holdings_count": 0 if is_dup_file else h_cnt,
                "encoding": enc,
                "duplicate": is_dup_file,
            })
            if not is_dup_file:
                trading_items.append(tr)

    # 1. 日常收支流水：去重 + 跳过 + 非收支分类
    existing = {
        (r[0], r[1])
        for r in conn.execute("SELECT source, order_no FROM flows WHERE order_no IS NOT NULL")
    }
    seen = set()
    for i, r in enumerate(flow_rows):
        r["id"] = i
        r["category_id"] = None
        r["prefilled"] = False
        r["verify_status"] = ""
        r["tag"] = r.get("tag", "")
        r["matched_info"] = None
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

    # 2. 信用卡 ↔ 支付宝/微信 双向交叉验证
    reconciliation, verified_db_ids = _cross_verify_credit_card(conn, flow_rows)

    # 3. 商户智能预填（仅对 ok 与 non_io 条目执行）
    for r in flow_rows:
        if r["state"] in ("ok", "non_io"):
            p = prefill(conn, r["merchant"], r.get("description", ""), r["type"])
            if p:
                r["type"] = p["type"]
                r["category_id"] = p["category_id"]
                r["prefilled"] = True

    # 4. 交易账户多文件合并预览
    trading_preview = _build_trading_preview(conn, trading_items)

    stats = {
        "parsed": len(flow_rows),
        "ok": sum(1 for r in flow_rows if r["state"] == "ok"),
        "verified_dup": sum(1 for r in flow_rows if r["state"] == "verified_dup"),
        "non_io": sum(1 for r in flow_rows if r["state"] == "non_io"),
        "skipped": sum(1 for r in flow_rows if r["state"] == "skipped"),
        "duplicate": sum(1 for r in flow_rows if r["state"] == "duplicate"),
        "uncategorized": sum(1 for r in flow_rows if r["checked"] and not r["category_id"]),
        "trading_accounts": len(trading_preview["accounts"]),
        "trading_months": len(trading_preview["monthly"]),
        "trading_holdings": len(trading_preview["holdings"]),
        "locked": len(locked_files),
    }

    return {
        "files": out_files,
        "rows": flow_rows,
        "reconciliation": reconciliation,
        "verified_db_ids": sorted(verified_db_ids),
        "trading": trading_preview,
        "locked_files": locked_files,
        "errors": errors,
        "stats": stats,
    }


_NON_CC_PAYMENT_TOKENS = (
    "余额宝", "账户余额", "零钱通", "零钱", "花呗", "亲属卡", "亲情卡",
    "白条", "月付", "储蓄卡", "借记卡", "红包", "积分", "先用后付", "小荷包",
)


def _is_incompatible_payment_method(pm: str, last4: str) -> bool:
    """判断钱包支付方式是否与目标信用卡明确冲突；未知/空支付方式返回 False 以保留兜底匹配。"""
    s = (pm or "").strip()
    if not s or s in ("/", "-", "其他", "未知"):
        return False
    # 明确标明该张信用卡尾号（含组合支付如「农业银行信用卡(1234)&红包」）
    if last4 and last4 in s:
        if ("储蓄卡" in s or "借记卡" in s) and "信用卡" not in s:
            return True
        return False
    # 含其他 4 位卡号（且非目标卡尾号）
    if last4 and re.search(r"\d{4}", s):
        return True
    # 明确使用钱包余额/余额宝/花呗/储蓄卡等非信用卡方式
    if any(tok in s for tok in _NON_CC_PAYMENT_TOKENS):
        return True
    # 明确指向其他银行（非农业银行）
    if "银行" in s and "农业" not in s and "农行" not in s:
        return True
    return False


def _cross_verify_credit_card(conn, flow_rows: list[dict]) -> tuple[dict | None, set[int]]:
    """信用卡消费/退货与支付宝/微信支出记录（含本批 + 数据库已有）交叉验证。"""
    cc_rows = [r for r in flow_rows if r["source"] == "credit_card" and r["state"] == "ok"]
    if not cc_rows:
        return None, set()

    cc_dates = [r["date"] for r in cc_rows]
    min_d = (datetime.strptime(min(cc_dates), "%Y-%m-%d") - timedelta(days=4)).strftime("%Y-%m-%d")
    max_d = (datetime.strptime(max(cc_dates), "%Y-%m-%d") + timedelta(days=4)).strftime("%Y-%m-%d")
    card_last4s = {r.get("card_last4") for r in cc_rows if r.get("card_last4")}

    # 构建候选池：本批 alipay/wechat 支出（跳过 skipped/duplicate 并按订单号去重）+ 数据库中时间段内的 alipay/wechat 支出
    candidates = []
    batch_orders = set()
    for r in flow_rows:
        if r["source"] in ("alipay", "wechat") and r.get("type") == "expense" and r["state"] not in ("skipped", "duplicate"):
            okey = (r["source"], r["order_no"]) if r.get("order_no") else None
            if okey and okey in batch_orders:
                continue
            if okey:
                batch_orders.add(okey)
            candidates.append({
                "origin": "batch",
                "ref": r,
                "db_id": None,
                "source": r["source"],
                "date": r["date"],
                "amount": r["amount"],
                "merchant": r["merchant"],
                "payment_method": r.get("payment_method", ""),
                "used": False,
            })

    db_rows = db.rows(conn.execute(
        "SELECT id, source, date, amount, merchant, order_no, payment_method "
        "FROM flows WHERE source IN ('alipay', 'wechat') AND type='expense' "
        "AND date BETWEEN ? AND ?",
        (min_d, max_d),
    ))
    for dr in db_rows:
        if dr.get("order_no") and (dr["source"], dr["order_no"]) in batch_orders:
            continue
        candidates.append({
            "origin": "db",
            "ref": dr,
            "db_id": dr["id"],
            "source": dr["source"],
            "date": dr["date"],
            "amount": dr["amount"],
            "merchant": dr["merchant"],
            "payment_method": dr.get("payment_method", "") or "",
            "used": False,
        })

    verified_db_ids: set[int] = set()
    matched_count = 0
    matched_amount = 0.0
    unique_count = 0
    unique_amount = 0.0
    unmatched_channel_count = 0
    unmatched_channel_amount = 0.0

    for cc in cc_rows:
        cc_d = datetime.strptime(cc["date"], "%Y-%m-%d")
        cc_amt = cc["amount"]
        hint = cc.get("channel_hint", "direct")
        last4 = cc.get("card_last4", "")

        best = None
        best_score = (999, 999, 999.0, 999)
        for cand in candidates:
            if cand["used"]:
                continue
            # 消费与退款同号（均正或均负）
            if (cc_amt > 0) != (cand["amount"] > 0):
                continue
            if hint in ("alipay", "wechat") and cand["source"] != hint:
                continue
            if hint == "direct":
                # 信用卡明确标注非支付宝/微信渠道（如 Google、美团支付、工本费）时不强行跨渠道误杀
                continue

            cd = datetime.strptime(cand["date"], "%Y-%m-%d")
            ddays = (cc_d - cd).days
            if ddays < -1 or ddays > 3:
                continue

            diff = abs(abs(cand["amount"]) - abs(cc_amt))
            pm = cand["payment_method"]
            if _is_incompatible_payment_method(pm, last4):
                continue
            has_promo = ("立减" in pm or "优惠" in pm)
            # 精确匹配（≤0.02）或支付宝碰一下立减（支付宝原价略高于信用卡实扣，差额 ≤15 元）
            if diff <= 0.02:
                exact_rank = 0
            elif has_promo and 0 < (abs(cand["amount"]) - abs(cc_amt)) <= 15.0:
                exact_rank = 1
            else:
                continue

            card_rank = 0 if (last4 and last4 in pm) else (1 if not pm else 2)
            score = (exact_rank, card_rank, round(diff, 2), abs(ddays))
            if score < best_score:
                best_score = score
                best = cand

        if best is not None:
            best["used"] = True
            diff_val = round(abs(best["amount"]) - abs(cc_amt), 2)
            src_lbl = parsers.SOURCE_NAMES.get(best["source"], best["source"])
            note = f"已与{src_lbl}核销（{best['date']} {best['merchant']}）"
            if abs(diff_val) > 0.02:
                note += f" · 立减差额 ¥{diff_val:.2f}"
            cc["state"] = "verified_dup"
            cc["checked"] = False
            cc["skip_reason"] = note
            cc["matched_info"] = {
                "source": best["source"],
                "date": best["date"],
                "merchant": best["merchant"],
                "amount": best["amount"],
                "diff": diff_val,
            }
            if best["origin"] == "batch":
                best["ref"]["verify_status"] = "verified"
            elif best["db_id"]:
                verified_db_ids.add(best["db_id"])
            matched_count += 1
            matched_amount += cc_amt
        else:
            # 尝试同日合并支付匹配（如淘宝多笔子单合并一次信用卡扣款）
            combo = _match_combined_checkout(cc, candidates) if hint in ("alipay", "wechat") and cc_amt > 0 else None
            if combo:
                for c in combo:
                    c["used"] = True
                    if c["origin"] == "batch":
                        c["ref"]["verify_status"] = "verified"
                    elif c["db_id"]:
                        verified_db_ids.add(c["db_id"])
                src_lbl = parsers.SOURCE_NAMES.get(hint, hint)
                merchants = " + ".join(c["merchant"][:10] for c in combo[:3])
                if len(combo) > 3:
                    merchants += f" 等{len(combo)}笔"
                cc["state"] = "verified_dup"
                cc["checked"] = False
                cc["skip_reason"] = f"已与{src_lbl}同日合并付款核销（{merchants}）"
                cc["matched_info"] = {
                    "source": hint,
                    "date": cc["date"],
                    "merchant": merchants,
                    "amount": round(sum(c["amount"] for c in combo), 2),
                    "diff": 0.0,
                    "combined": len(combo),
                }
                matched_count += 1
                matched_amount += cc_amt
            elif hint == "direct":
                cc["tag"] = "信用卡独有"
                unique_count += 1
                unique_amount += cc_amt
            else:
                cc["tag"] = "渠道未匹配"
                unmatched_channel_count += 1
                unmatched_channel_amount += cc_amt

    # 反向统计：信用卡账单覆盖周期内，支付宝/微信标明用该信用卡付款但未在信用卡账单中匹配到的记录
    cycles = sorted({(r.get("cycle_start", ""), r.get("cycle_end", "")) for r in cc_rows if r.get("cycle_start")})
    reverse_unmatched = []
    for cand in candidates:
        if cand["used"]:
            continue
        pm = cand["payment_method"]
        if not any(l4 in pm for l4 in card_last4s):
            continue
        if cycles and not any(cs <= cand["date"] <= ce for cs, ce in cycles):
            continue
        reverse_unmatched.append({
            "source": cand["source"],
            "date": cand["date"],
            "merchant": cand["merchant"],
            "amount": cand["amount"],
            "payment_method": pm,
        })

    reconciliation = {
        "cards": sorted(card_last4s),
        "cycles": [{"start": s, "end": e} for s, e in cycles],
        "cc_total_count": len(cc_rows),
        "cc_total_amount": round(sum(r["amount"] for r in cc_rows), 2),
        "matched_count": matched_count,
        "matched_amount": round(matched_amount, 2),
        "unique_count": unique_count,
        "unique_amount": round(unique_amount, 2),
        "unmatched_channel_count": unmatched_channel_count,
        "unmatched_channel_amount": round(unmatched_channel_amount, 2),
        "reverse_unmatched_count": len(reverse_unmatched),
        "reverse_unmatched_amount": round(sum(x["amount"] for x in reverse_unmatched), 2),
        "reverse_unmatched_samples": reverse_unmatched[:20],
    }
    return reconciliation, verified_db_ids


def _match_combined_checkout(cc: dict, candidates: list[dict]) -> list[dict] | None:
    """检查同日（或前 1 日）未使用、同渠道、同卡尾号的多笔子单金额之和是否等于该笔信用卡合并扣款。"""
    hint = cc.get("channel_hint")
    last4 = cc.get("card_last4", "")
    target = round(cc["amount"] * 100)
    cc_d = datetime.strptime(cc["date"], "%Y-%m-%d")
    pool = []
    for c in candidates:
        if c["used"] or c["source"] != hint or c["amount"] <= 0:
            continue
        if last4 and c["payment_method"] and last4 not in c["payment_method"]:
            continue
        ddays = (cc_d - datetime.strptime(c["date"], "%Y-%m-%d")).days
        if 0 <= ddays <= 1:
            pool.append(c)
    if len(pool) < 2 or len(pool) > 12:
        return None
    # 轻量回溯求子集和（池内最多 12 笔，极快）
    cents = [round(c["amount"] * 100) for c in pool]
    n = len(pool)

    def dfs(idx: int, acc: int, chosen: list[int]):
        if len(chosen) >= 2 and abs(acc - target) <= 2:
            return chosen
        if idx >= n or acc > target + 2:
            return None
        res = dfs(idx + 1, acc + cents[idx], chosen + [idx])
        if res is not None:
            return res
        return dfs(idx + 1, acc, chosen)

    hit = dfs(0, 0, [])
    return [pool[i] for i in hit] if hit else None


def _build_trading_preview(conn, trading_items: list[dict]) -> dict:
    if not trading_items:
        return {"accounts": [], "monthly": [], "holdings": []}

    merged = trading_parsers.merge_trading_batch(trading_items)
    acct_meta = {
        r["id"]: r
        for r in db.rows(conn.execute("SELECT id, name, currency, category, sort FROM trading_accounts ORDER BY sort"))
    }
    by_acct_m = defaultdict(list)
    for m in merged["monthly"]:
        by_acct_m[m["account_id"]].append(m)
    by_acct_h = defaultdict(list)
    for h in merged["holdings"]:
        by_acct_h[h["account_id"]].append(h)

    accounts = []
    for aid in sorted(set(by_acct_m) | set(by_acct_h), key=lambda x: acct_meta.get(x, {}).get("sort", 99)):
        mlist = sorted(by_acct_m[aid], key=lambda x: x["month"])
        hlist = by_acct_h[aid]
        meta = acct_meta.get(aid, {"name": aid, "currency": mlist[0]["currency"] if mlist else "CNY"})
        eq_months = [m for m in mlist if m["ending_equity"] is not None]
        latest_eq = eq_months[-1]["ending_equity"] if eq_months else None
        latest_eq_month = eq_months[-1]["month"] if eq_months else None
        int_xfer = sum(
            m["metrics"].get("internal_in_usd", 0.0) + m["metrics"].get("internal_out_usd", 0.0)
            for m in mlist
        )
        accounts.append({
            "account_id": aid,
            "name": meta["name"],
            "currency": meta["currency"],
            "checked": True,
            "months_count": len(mlist),
            "month_from": mlist[0]["month"] if mlist else "",
            "month_to": mlist[-1]["month"] if mlist else "",
            "holdings_count": len(hlist),
            "latest_equity": latest_eq,
            "latest_equity_month": latest_eq_month,
            "total_net_inflow": round(sum(m["net_inflow"] for m in mlist), 2),
            "total_realized_pnl": round(sum(m["realized_pnl"] for m in mlist), 2),
            "total_yield": round(sum(m["yield_income"] for m in mlist), 2),
            "total_fees": round(sum(m["fees"] for m in mlist), 2),
            "total_funding_fee": round(sum(m["funding_fee"] for m in mlist), 2),
            "internal_transfer_usd": round(int_xfer, 2),
        })

    return {"accounts": accounts, "monthly": merged["monthly"], "holdings": merged["holdings"]}


def confirm(conn, payload):
    """兼容原有 confirm(conn, rows_list) 以及新的统一 payload dict 入账。"""
    if isinstance(payload, list):
        rows = payload
        trading_monthly = []
        trading_holdings = []
        verified_db_ids = []
    else:
        rows = payload.get("rows") or []
        tr = payload.get("trading") or {}
        trading_monthly = tr.get("monthly") or []
        trading_holdings = tr.get("holdings") or []
        verified_db_ids = payload.get("verified_db_ids") or []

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
            "tag": (r.get("tag") or "").strip(),
            "payment_method": (r.get("payment_method") or "").strip(),
            "verify_status": (r.get("verify_status") or "").strip(),
        })

    with db.lock():
        backup.create("import")
        ts = db.now()
        flow_n = 0
        for r in validated:
            if r["order_no"] and conn.execute(
                "SELECT 1 FROM flows WHERE source=? AND order_no=?",
                (r["source"], r["order_no"]),
            ).fetchone():
                continue
            conn.execute(
                "INSERT INTO flows(date,amount,type,category_id,source,order_no,merchant,description,tag,payment_method,verify_status,created,updated)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    r["date"], r["amount"], r["type"], r["category_id"], r["source"],
                    r["order_no"], r["merchant"], r["description"], r["tag"],
                    r["payment_method"], r["verify_status"], ts, ts,
                ),
            )
            flow_n += 1

        # 回标数据库已有支付宝/微信流水的交叉核销状态
        for fid in verified_db_ids:
            conn.execute(
                "UPDATE flows SET verify_status='verified', updated=? WHERE id=? AND verify_status=''",
                (ts, int(fid)),
            )

        # 幂等写入交易账户月度汇总（纯原币种；若新批次未提供期末快照则保留已有非空快照）
        tm_n = 0
        for m in trading_monthly:
            merged_m = dict(m)
            existing_tm = db.one(conn.execute(
                "SELECT ending_equity, cash_balance, invest_value, breakdown_json, metrics_json "
                "FROM trading_monthly WHERE account_id=? AND month=?",
                (m["account_id"], m["month"]),
            ))
            if existing_tm:
                for vk in ("ending_equity", "cash_balance", "invest_value"):
                    if merged_m.get(vk) is None and existing_tm[vk] is not None:
                        merged_m[vk] = existing_tm[vk]
                if not merged_m.get("breakdown") and existing_tm["breakdown_json"]:
                    merged_m["breakdown"] = json.loads(existing_tm["breakdown_json"])
                old_metrics = json.loads(existing_tm["metrics_json"] or "{}")
                inc_metrics = dict(merged_m.get("metrics") or {})
                for tk in ("internal_in_usd", "internal_out_usd"):
                    if tk in old_metrics and tk not in inc_metrics:
                        inc_metrics[tk] = old_metrics[tk]
                merged_m["metrics"] = inc_metrics

            conn.execute(
                "INSERT OR REPLACE INTO trading_monthly("
                "account_id,month,currency,deposit,withdraw,net_inflow,realized_pnl,"
                "yield_income,fees,funding_fee,trade_count,trade_volume,"
                "ending_equity,cash_balance,invest_value,breakdown_json,metrics_json,updated"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    merged_m["account_id"], merged_m["month"], merged_m["currency"],
                    round(float(merged_m.get("deposit", 0)), 2),
                    round(float(merged_m.get("withdraw", 0)), 2),
                    round(float(merged_m.get("net_inflow", 0)), 2),
                    round(float(merged_m.get("realized_pnl", 0)), 2),
                    round(float(merged_m.get("yield_income", 0)), 2),
                    round(float(merged_m.get("fees", 0)), 2),
                    round(float(merged_m.get("funding_fee", 0)), 2),
                    int(merged_m.get("trade_count", 0)),
                    round(float(merged_m.get("trade_volume", 0)), 2),
                    round(float(merged_m["ending_equity"]), 2) if merged_m.get("ending_equity") is not None else None,
                    round(float(merged_m["cash_balance"]), 2) if merged_m.get("cash_balance") is not None else None,
                    round(float(merged_m["invest_value"]), 2) if merged_m.get("invest_value") is not None else None,
                    json.dumps(merged_m.get("breakdown") or {}, ensure_ascii=False),
                    json.dumps(merged_m.get("metrics") or {}, ensure_ascii=False),
                    ts,
                ),
            )
            tm_n += 1

        # 按 (account_id, as_of) 幂等替换持仓快照
        th_n = 0
        by_acct_asof = defaultdict(list)
        for h in trading_holdings:
            by_acct_asof[(h["account_id"], h["as_of"])].append(h)
        for (aid, as_of), hlist in by_acct_asof.items():
            conn.execute(
                "DELETE FROM trading_holdings WHERE account_id=? AND as_of=?",
                (aid, as_of),
            )
            for h in hlist:
                conn.execute(
                    "INSERT INTO trading_holdings("
                    "account_id,as_of,asset_class,symbol,name,quantity,currency,"
                    "price,cost_price,market_value,unrealized_pnl,extra_json"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        aid, as_of, h["asset_class"], h.get("symbol", ""), h["name"],
                        float(h.get("quantity", 0)), h["currency"],
                        float(h["price"]) if h.get("price") is not None else None,
                        float(h["cost_price"]) if h.get("cost_price") is not None else None,
                        round(float(h.get("market_value", 0)), 2),
                        round(float(h["unrealized_pnl"]), 2) if h.get("unrealized_pnl") is not None else None,
                        json.dumps(h.get("extra") or {}, ensure_ascii=False),
                    ),
                )
                th_n += 1

        conn.commit()
    return {"count": flow_n, "trading_months": tm_n, "trading_holdings": th_n}
