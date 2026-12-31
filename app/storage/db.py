"""SQLite 存储：单文件 data/finance.db，7 张极简表。"""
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
  grp TEXT NOT NULL,               -- salary / invest / deduct / consume
  name TEXT NOT NULL,
  sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS templates (
  id INTEGER PRIMARY KEY,
  day INTEGER NOT NULL,            -- 1..31
  type TEXT NOT NULL,              -- income / expense
  category_id INTEGER REFERENCES categories(id),
  merchant TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  amount REAL NOT NULL,
  sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  hidden INTEGER NOT NULL DEFAULT 0,
  sort INTEGER NOT NULL DEFAULT 0,
  created TEXT
);

CREATE TABLE IF NOT EXISTS flows (
  id INTEGER PRIMARY KEY,
  date TEXT NOT NULL,
  amount REAL NOT NULL,            -- 人民币；退款为负数支出
  type TEXT NOT NULL,              -- income / expense
  category_id INTEGER REFERENCES categories(id),
  source TEXT NOT NULL,            -- alipay / wechat / manual / template
  order_no TEXT,
  merchant TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  tag TEXT NOT NULL DEFAULT '',
  created TEXT,
  updated TEXT
);
CREATE INDEX IF NOT EXISTS flows_date ON flows(date);
CREATE INDEX IF NOT EXISTS flows_merchant ON flows(merchant);
CREATE INDEX IF NOT EXISTS flows_order ON flows(source, order_no);

CREATE TABLE IF NOT EXISTS snapshots (
  month TEXT PRIMARY KEY,          -- YYYY-MM
  date TEXT NOT NULL,              -- 盘点日期 YYYY-MM-DD
  created TEXT,
  updated TEXT
);

CREATE TABLE IF NOT EXISTS snap_balances (
  month TEXT NOT NULL,
  account_id INTEGER NOT NULL,
  balance REAL,                    -- 人民币；负债填负数；未填为 NULL
  PRIMARY KEY (month, account_id)
);
"""

GRP_ORDER = ["salary", "invest", "deduct", "consume"]
GRP_TYPE = {
    "salary": "income",
    "invest": "income",
    "deduct": "expense",
    "consume": "expense",
}
GRP_LABELS = {
    "salary": "工资收入",
    "invest": "投资与其他收入",
    "deduct": "工资减扣",
    "consume": "消费支出",
}

DEFAULT_CATEGORIES = [
    ("salary", ["基本工资", "绩效与奖金"]),
    ("invest", ["利息与分红", "其他收入"]),
    ("deduct", ["社保", "公积金", "个人所得税"]),
    ("consume", [
        "餐饮食品", "住房通信", "交通出行", "日用购物",
        "数码与订阅", "医疗健康", "人情往来", "其他消费",
    ]),
]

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
    return conn


def init(conn):
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        sort = 0
        for grp, names in DEFAULT_CATEGORIES:
            for name in names:
                sort += 1
                conn.execute(
                    "INSERT INTO categories(grp, name, sort) VALUES (?,?,?)",
                    (grp, name, sort),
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
