"""SQLite 存储：单文件 data/finance.db，核心收支表 + 交易账户汇总与持仓表。"""
import json
import os
import sqlite3
import threading
from datetime import datetime

from .. import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY,
  grp TEXT NOT NULL,               -- salary / invest / deduct / consume / realized
  name TEXT NOT NULL,
  sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS flows (
  id INTEGER PRIMARY KEY,
  date TEXT NOT NULL,
  amount REAL NOT NULL,            -- 人民币；退款为负数支出
  type TEXT NOT NULL,              -- income / expense
  category_id INTEGER REFERENCES categories(id),
  source TEXT NOT NULL,            -- alipay / wechat / credit_card / manual / template
  order_no TEXT,
  merchant TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  tag TEXT NOT NULL DEFAULT '',
  payment_method TEXT NOT NULL DEFAULT '',
  verify_status TEXT NOT NULL DEFAULT '',
  created TEXT,
  updated TEXT
);
CREATE INDEX IF NOT EXISTS flows_date ON flows(date);
CREATE INDEX IF NOT EXISTS flows_merchant ON flows(merchant);
CREATE INDEX IF NOT EXISTS flows_order ON flows(source, order_no);

CREATE TABLE IF NOT EXISTS trading_accounts (
  id TEXT PRIMARY KEY,             -- eastmoney / zabank / binance / okx / alipay_fund
  name TEXT NOT NULL,
  currency TEXT NOT NULL,          -- 主计价原币种：CNY / HKD / USD
  category TEXT NOT NULL,          -- broker / bank_invest / crypto / fund
  sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS trading_monthly (
  account_id TEXT NOT NULL REFERENCES trading_accounts(id),
  month TEXT NOT NULL,             -- YYYY-MM
  currency TEXT NOT NULL,          -- 原币种，不落库折算人民币
  deposit REAL NOT NULL DEFAULT 0,          -- 当月外部转入/入金（原币）
  withdraw REAL NOT NULL DEFAULT 0,         -- 当月外部转出/出金（原币，正数）
  net_inflow REAL NOT NULL DEFAULT 0,       -- deposit - withdraw
  realized_pnl REAL NOT NULL DEFAULT 0,     -- 已实现盈亏（原币）
  yield_income REAL NOT NULL DEFAULT 0,     -- 利息/分红/质押/理财/空投收益（原币）
  fees REAL NOT NULL DEFAULT 0,             -- 手续费/印花税/过户费/强平费（正数表示消耗）
  funding_fee REAL NOT NULL DEFAULT 0,      -- 合约资金费净额（正=收入，负=支出）
  trade_count INTEGER NOT NULL DEFAULT 0,   -- 交易笔数
  trade_volume REAL NOT NULL DEFAULT 0,     -- 交易成交额（原币）
  ending_equity REAL,                       -- 月末总资产（原币，未知为 NULL）
  cash_balance REAL,                        -- 月末现金/活期/可用（原币）
  invest_value REAL,                        -- 月末持仓/理财市值（原币）
  breakdown_json TEXT NOT NULL DEFAULT '{}',-- 子账户或资产大类拆解 JSON
  metrics_json TEXT NOT NULL DEFAULT '{}',  -- 扩展指标（合约胜率、跨所互转标记等）
  updated TEXT,
  PRIMARY KEY (account_id, month)
);
CREATE INDEX IF NOT EXISTS trading_monthly_ym ON trading_monthly(month);

CREATE TABLE IF NOT EXISTS trading_holdings (
  id INTEGER PRIMARY KEY,
  account_id TEXT NOT NULL REFERENCES trading_accounts(id),
  as_of TEXT NOT NULL,             -- 快照日期 YYYY-MM-DD
  asset_class TEXT NOT NULL,       -- stock_a / etf / stock_hk / stock_us / fund / crypto / cash / earn
  symbol TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL,
  quantity REAL NOT NULL DEFAULT 0,
  currency TEXT NOT NULL,          -- 原币种
  price REAL,
  cost_price REAL,
  market_value REAL NOT NULL DEFAULT 0,     -- 原币市值
  unrealized_pnl REAL,                      -- 原币浮盈亏（如有）
  extra_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS trading_holdings_acct ON trading_holdings(account_id, as_of);

CREATE TABLE IF NOT EXISTS asset_items (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  bucket TEXT NOT NULL,            -- cash(货币资金) / invest(金融资产) / alt(另类资产) / liability(负债)
  currency TEXT NOT NULL DEFAULT 'CNY',
  sort INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS asset_snapshots (
  month TEXT NOT NULL,             -- YYYY-MM
  item_id INTEGER NOT NULL REFERENCES asset_items(id) ON DELETE CASCADE,
  amount REAL NOT NULL DEFAULT 0,  -- 原币种金额（负债以正数录入，汇总净资产时扣除）
  updated TEXT,
  PRIMARY KEY (month, item_id)
);
CREATE INDEX IF NOT EXISTS asset_snapshots_month ON asset_snapshots(month);

CREATE TABLE IF NOT EXISTS balance_history (
  month TEXT PRIMARY KEY,          -- YYYY-MM 历史月度资产结构快照（如从 Excel 回填的 1-7 月）
  assets REAL NOT NULL DEFAULT 0,
  liabilities REAL NOT NULL DEFAULT 0,
  net_worth REAL NOT NULL DEFAULT 0,
  bucket_json TEXT NOT NULL DEFAULT '{}',
  currency_json TEXT NOT NULL DEFAULT '{}',
  platform_json TEXT NOT NULL DEFAULT '{}',
  updated TEXT
);
"""

GRP_ORDER = ["salary", "invest", "deduct", "consume", "realized"]
GRP_TYPE = {
    "salary": "income",
    "invest": "income",
    "deduct": "expense",
    "consume": "expense",
    "realized": "income",
}
GRP_LABELS = {
    "salary": "工资收入",
    "invest": "投资与其他收入",
    "deduct": "工资减扣",
    "consume": "消费支出",
    "realized": "已实现投资损益",
}

DEFAULT_CATEGORIES = [
    ("salary", ["基本工资", "绩效与奖金"]),
    ("invest", ["利息与分红", "其他收入"]),
    ("deduct", ["养老保险", "医疗保险", "失业保险", "住房公积金", "个人所得税"]),
    ("consume", [
        "餐饮食品", "住房通信", "交通出行", "日用购物",
        "线上消费", "医疗健康", "人情往来", "其他消费",
    ]),
    ("realized", ["已实现投资损益"]),
]

DEFAULT_ASSET_ITEMS = [
    ("支付宝活期", "cash", "CNY", 1),
    ("银行卡活期", "cash", "CNY", 2),
    ("微信零钱", "cash", "CNY", 3),
    ("UUYP 饰品", "alt", "CNY", 4),
    ("花呗 / 信用卡", "liability", "CNY", 5),
]

DEFAULT_TRADING_ACCOUNTS = [
    ("eastmoney", "东方财富", "CNY", "broker", 1),
    ("zabank", "ZA Bank", "HKD", "bank_invest", 2),
    ("binance", "Binance", "USD", "crypto", 3),
    ("okx", "OKX", "USD", "crypto", 4),
    ("alipay_fund", "蚂蚁基金", "CNY", "fund", 5),
]

DEFAULT_FX_RATES = {
    "CNY": 1.0,
    "USD": 7.20,
    "HKD": 0.92,
}

_lock = threading.RLock()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def migrate_legacy_db() -> bool:
    """若未指定自定义库路径，且旧 data/wealthx.db 存在而新 data/finance.db 不存在，自动重命名迁移。"""
    if os.environ.get("FINANCEX_DB"):
        return False
    if config.DB_PATH != config.DEFAULT_DB_PATH:
        return False
    if not config.DB_PATH.exists() and config.LEGACY_DB_PATH.exists():
        config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        config.LEGACY_DB_PATH.rename(config.DB_PATH)
        return True
    return False


def connect(path=None):
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.DatabaseError:
        pass
    return conn


def _ensure_column(conn, table: str, col: str, ddl: str):
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init(conn):
    conn.executescript(SCHEMA)
    _ensure_column(conn, "flows", "payment_method", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "flows", "verify_status", "TEXT NOT NULL DEFAULT ''")
    if conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        sort = 0
        for grp, names in DEFAULT_CATEGORIES:
            for name in names:
                sort += 1
                conn.execute(
                    "INSERT INTO categories(grp, name, sort) VALUES (?,?,?)",
                    (grp, name, sort),
                )
    elif not conn.execute("SELECT 1 FROM meta WHERE key='migrated_realized_v1'").fetchone():
        if not conn.execute("SELECT 1 FROM categories WHERE grp='realized'").fetchone():
            sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories").fetchone()[0]
            conn.execute("INSERT INTO categories(grp, name, sort) VALUES ('realized', '已实现投资损益', ?)", (sort,))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('migrated_realized_v1', '1')")
    if conn.execute("SELECT COUNT(*) FROM asset_items").fetchone()[0] == 0:
        for name, bucket, ccy, sort in DEFAULT_ASSET_ITEMS:
            conn.execute(
                "INSERT INTO asset_items(name, bucket, currency, sort) VALUES (?,?,?,?)",
                (name, bucket, ccy, sort),
            )
    for aid, name, ccy, cat, sort in DEFAULT_TRADING_ACCOUNTS:
        conn.execute(
            "INSERT OR IGNORE INTO trading_accounts(id, name, currency, category, sort)"
            " VALUES (?,?,?,?,?)",
            (aid, name, ccy, cat, sort),
        )
    if not conn.execute("SELECT 1 FROM meta WHERE key='fx_rates'").fetchone():
        conn.execute(
            "INSERT INTO meta(key, value) VALUES ('fx_rates', ?)",
            (json.dumps(DEFAULT_FX_RATES, ensure_ascii=False),),
        )
    conn.commit()


def lock():
    """写操作与备份互斥。"""
    return _lock


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def one(cur):
    r = cur.fetchone()
    return dict(r) if r else None
