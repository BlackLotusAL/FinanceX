"""HTTP API 端到端流程与本地安全护栏（Host / Origin / CSRF / 参数校验）测试。"""
import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from app import config
from app.storage import db
from app.web.http import Handler

_tmp = tempfile.mkdtemp()


class TestHttpApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config.DB_PATH = Path(_tmp) / "http.db"
        config.BACKUP_DIR = Path(_tmp) / "http_bk"
        conn = db.connect()
        db.init(conn)
        conn.close()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        payload = json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else body
        if isinstance(body, (dict, list)) and "Content-Type" not in h:
            h["Content-Type"] = "application/json"
        c.request(method, path, body=payload, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = raw
        return r.status, data

    def test_security_guards(self):
        body = '{"date":"2026-09-01","amount":1,"type":"income"}'
        self.assertEqual(self.req("GET", "/api/meta", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(
            self.req("POST", "/api/flows", body, {"Content-Type": "text/plain", "Origin": "https://evil.example"})[0],
            403,
        )
        self.assertEqual(self.req("POST", "/api/flows", body, {"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(
            self.req("POST", "/api/flows", body, {"Content-Type": "application/json", "Origin": "https://evil.example"})[0],
            403,
        )
        self.assertEqual(self.req("GET", "/api/is?year=%3Cimg%3E")[0], 400)
        self.assertEqual(self.req("GET", "/api/overview?year=bad")[0], 400)
        self.assertEqual(self.req("GET", "/api/bills?month=bad")[0], 400)

    def test_end_to_end_flows_overview_categories(self):
        st, meta = self.req("GET", "/api/meta")
        self.assertEqual(st, 200)
        self.assertEqual(meta["version"], "2.0.0")
        self.assertEqual(len(meta["categories"]), 18)
        self.assertIn("latest_month", meta)
        self.assertNotIn("accounts", meta)

        # 新建与修改、总览图表与删除流水
        st, created = self.req("POST", "/api/flows", {
            "date": "2026-09-10", "amount": 88.5, "type": "expense", "merchant": "咖啡店",
        })
        self.assertEqual(st, 200)
        fid = created["id"]
        food = next(c["id"] for c in meta["categories"] if c["name"] == "餐饮食品")
        self.assertEqual(self.req("PUT", f"/api/flows/{fid}", {"category_id": food})[0], 200)
        st, bills = self.req("GET", "/api/bills?month=2026-09")
        self.assertEqual(bills["counts"]["all"], 1)
        self.assertEqual(bills["counts"]["uncategorized"], 0)

        st, ov = self.req("GET", "/api/overview?year=2026")
        self.assertEqual(st, 200)
        self.assertFalse(ov["empty"])
        self.assertEqual(len(ov["monthly"]), 12)
        self.assertEqual(len(ov["recent_12"]), 12)
        self.assertEqual(ov["total"]["consume"], 88.5)
        self.assertEqual(ov["consume_breakdown"][0]["name"], "餐饮食品")

        self.assertEqual(self.req("DELETE", f"/api/flows/{fid}")[0], 200)

        # 分类增删改
        st, nc = self.req("POST", "/api/categories", {"grp": "consume", "name": "宠物"})
        self.assertEqual(st, 200)
        self.assertEqual(self.req("PUT", f"/api/categories/{nc['id']}", {"name": "宠物开销"})[0], 200)
        self.assertEqual(self.req("DELETE", f"/api/categories/{nc['id']}")[0], 200)

        # 确认已移除的旧接口均返回 404
        for m, gone in (
            ("GET", "/api/holdings"),
            ("GET", "/api/cf"),
            ("GET", "/api/bs"),
            ("POST", "/api/accounts"),
            ("GET", "/api/stocktake"),
            ("POST", "/api/stocktake"),
            ("GET", "/api/templates"),
            ("POST", "/api/templates"),
            ("POST", "/api/templates/apply"),
            ("POST", "/api/templates/apply-prev"),
            ("GET", "/api/fx"),
            ("PUT", "/api/fx"),
            ("POST", "/api/import/scan-dir"),
            ("POST", "/api/trading/sync-yield"),
        ):
            self.assertEqual(self.req(m, gone, {} if m in ("POST", "PUT") else None)[0], 404)

        # 静态资源与 CSV 导出
        self.assertEqual(self.req("GET", "/")[0], 200)
        self.assertEqual(self.req("GET", "/css/app.css")[0], 200)
        self.assertEqual(self.req("GET", "/api/export.csv")[0], 200)


if __name__ == "__main__":
    unittest.main()
