"""启动入口：python -m app [--port 8730] [--no-browser]"""
import argparse
import sys
import threading
import webbrowser

if sys.version_info < (3, 12):
    sys.exit(f"FinanceX 需要 Python 3.12 及以上版本，当前为 {sys.version.split()[0]}。")

from . import config
from .storage import backup, db
from .web.http import serve


def main():
    ap = argparse.ArgumentParser(description="FinanceX 本机离线个人财务管理")
    ap.add_argument("--port", type=int, default=config.PORT)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    if db.migrate_legacy_db():
        print(f"已自动将旧数据文件迁移至：{config.DB_PATH}")

    conn = db.connect()
    try:
        db.init(conn)
    finally:
        conn.close()
    backup.create("startup")

    httpd = serve(args.port)
    url = f"http://{config.HOST}:{args.port}/"
    print(f"FinanceX v2 已启动：{url}")
    print(f"数据文件：{config.DB_PATH}")
    print("关闭此窗口即退出。")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
