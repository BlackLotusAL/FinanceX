"""运行配置：单文件 SQLite 路径、备份目录与本机服务端口。"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"

DEFAULT_DB_PATH = (ROOT / "data" / "finance.db").resolve()
LEGACY_DB_PATH = (ROOT / "data" / "wealthx.db").resolve()

DB_PATH = Path(os.environ.get("FINANCEX_DB", DEFAULT_DB_PATH)).resolve()
DATA_DIR = DB_PATH.parent
BACKUP_DIR = DATA_DIR / "backups"

HOST = "127.0.0.1"
PORT = int(os.environ.get("FINANCEX_PORT", "8730"))

BACKUP_KEEP = 10
