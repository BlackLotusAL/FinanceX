"""统一自动备份：每日首次启动限 1 份 + 导入前备份，全局保留最近 10 份。"""
import sqlite3
from datetime import datetime
from pathlib import Path

from .. import config
from . import db

KINDS = {
    "startup": "每日首次启动备份",
    "import": "导入前备份",
    "manual": "手动备份",
    "restore": "恢复前自动备份",
}


def _dir() -> Path:
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    return config.BACKUP_DIR


def _stamp_key(path: Path) -> str:
    parts = path.stem.split("-", 1)
    return parts[1] if len(parts) == 2 else ""


def _valid_files():
    out = []
    for f in _dir().glob("*.db"):
        kind, _, rest = f.stem.partition("-")
        if kind not in KINDS:
            continue
        try:
            t = datetime.strptime(rest[:15], "%Y%m%d-%H%M%S")
        except ValueError:
            continue
        out.append((f, kind, t))
    out.sort(key=lambda item: _stamp_key(item[0]), reverse=True)
    return out


def create(kind: str):
    if kind not in KINDS:
        raise ValueError(f"未知备份类型：{kind}")
    if not config.DB_PATH.exists():
        return None
    with db.lock():
        bdir = _dir()
        now = datetime.now()
        if kind == "startup":
            today_prefix = f"startup-{now.strftime('%Y%m%d')}-"
            if any(bdir.glob(f"{today_prefix}*.db")):
                return None
        stamp = now.strftime("%Y%m%d-%H%M%S-%f")[:-3]
        path = bdir / f"{kind}-{stamp}.db"
        src = sqlite3.connect(str(config.DB_PATH))
        dst = sqlite3.connect(str(path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        prune()
        return path


def prune():
    """全局按时间倒序保留最近 BACKUP_KEEP 份。"""
    files = _valid_files()
    for f, _, _ in files[config.BACKUP_KEEP:]:
        try:
            f.unlink()
        except OSError:
            pass


def listing():
    out = []
    for f, kind, t in _valid_files():
        out.append({
            "file": f.name,
            "kind": kind,
            "label": KINDS[kind],
            "time": t.strftime("%Y-%m-%d %H:%M:%S"),
            "size": f.stat().st_size,
        })
    return out


def resolve_file(filename: str) -> Path | None:
    """严格在有效备份列表中按文件名定位路径，杜绝路径穿越。"""
    name = (filename or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    for f, _, _ in _valid_files():
        if f.name == name:
            return f
    return None


def restore(filename: str) -> Path:
    """从指定备份安全恢复：恢复前先自动备份当前库，再使用 SQLite 在线 backup() 覆盖恢复。"""
    src_path = resolve_file(filename)
    if not src_path:
        raise LookupError("指定的备份文件不存在")
    # 恢复前先为当前库留一份防后悔备份
    create("restore")
    with db.lock():
        src = sqlite3.connect(str(src_path))
        dst = sqlite3.connect(str(config.DB_PATH))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
    return src_path
