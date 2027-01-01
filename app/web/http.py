"""本地 HTTP 服务：仅监听 127.0.0.1，含防 DNS 重绑定与防 CSRF 护栏。"""
import json
import mimetypes
import re
import traceback
from datetime import date as Date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import config
from ..services import reports
from ..storage import backup, db
from .routes import ROUTES, ApiError

_QUERY_FORMATS = {
    "year": re.compile(r"\d{4}"),
    "month": re.compile(r"\d{4}-\d{2}"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "FinanceX"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: bytes, ctype="application/json; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj):
        self._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def _forbidden_reason(self, method: str):
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").lower() not in allowed:
            return "Host 不被允许"
        if method == "GET":
            return None
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() not in {f"http://{h}" for h in allowed}:
            return "跨站请求被拒绝"
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return "跨站请求被拒绝"
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if int(self.headers.get("Content-Length") or 0) and ctype != "application/json":
            return "请求须为 JSON"
        if method == "POST" and ctype != "application/json":
            return "请求须为 JSON"
        return None

    def _handle(self, method: str):
        reason = self._forbidden_reason(method)
        if reason:
            return self._json(403, {"error": reason})
        url = urlparse(self.path)
        path = url.path
        if not path.startswith("/api/"):
            if method != "GET":
                return self._json(405, {"error": "method not allowed"})
            return self._static(path)

        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        for k, rx in _QUERY_FORMATS.items():
            if k in q and q[k] != "" and not rx.fullmatch(q[k]):
                return self._json(400, {"error": f"参数 {k} 格式无效"})

        if path == "/api/export.csv" and method == "GET":
            conn = db.connect()
            try:
                data = reports.export_csv(conn)
            finally:
                conn.close()
            name = f"financex-flows-{Date.today().isoformat()}.csv"
            return self._send(
                200,
                data,
                "text/csv; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="{name}"'},
            )

        if path == "/api/export-is.csv" and method == "GET":
            conn = db.connect()
            try:
                y = q.get("year") or None
                data, actual_y = reports.export_income_statement_csv(conn, y)
            finally:
                conn.close()
            name = f"financex-is-{actual_y}.csv"
            return self._send(
                200,
                data,
                "text/csv; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="{name}"'},
            )

        if path.startswith("/api/backups/") and method == "GET":
            fname = path[len("/api/backups/"):]
            target = backup.resolve_file(fname)
            if not target:
                return self._json(404, {"error": "备份文件不存在"})
            return self._send(
                200,
                target.read_bytes(),
                "application/octet-stream",
                {"Content-Disposition": f'attachment; filename="{target.name}"'},
            )

        body = {}
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                return self._json(400, {"error": "请求格式错误"})

        for m, rx, fn in ROUTES:
            if m != method:
                continue
            mt = rx.match(path)
            if not mt:
                continue
            conn = db.connect()
            try:
                return self._json(200, fn(conn, q, body, *[int(g) for g in mt.groups()]))
            except ApiError as e:
                conn.rollback()
                return self._json(e.status, {"error": str(e)})
            except ValueError as e:
                conn.rollback()
                return self._json(400, {"error": str(e)})
            except LookupError as e:
                conn.rollback()
                return self._json(404, {"error": str(e)})
            except Exception as e:
                traceback.print_exc()
                try:
                    conn.rollback()
                except Exception:
                    pass
                return self._json(500, {"error": f"服务器错误：{e}"})
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        return self._json(404, {"error": "接口不存在"})

    def _static(self, path: str):
        if path in ("/", "/index.html"):
            path = "/index.html"
        target = (config.STATIC_DIR / path.lstrip("/")).resolve()
        if config.STATIC_DIR.resolve() not in target.parents or not target.is_file():
            target = config.STATIC_DIR / "index.html"
        st = target.stat()
        etag = f'"{st.st_mtime_ns}-{st.st_size}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        if target.suffix == ".js":
            ctype = "text/javascript; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


def serve(port=None):
    httpd = ThreadingHTTPServer((config.HOST, port or config.PORT), Handler)
    httpd.daemon_threads = True
    return httpd
