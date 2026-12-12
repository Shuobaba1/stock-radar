# -*- coding: utf-8 -*-
"""本地小服务：静态页面 + JSON API。

只监听 127.0.0.1，不对外暴露。
启动后自动打开浏览器。
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core import db, service, sources

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")

MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
        ".ico": "image/x-icon", ".png": "image/png"}


class Handler(BaseHTTPRequestHandler):
    server_version = "StockWatch/1.0"

    def log_message(self, fmt, *args):  # 静默，避免刷屏
        pass

    # ------------------------------------------------------------ 输出
    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, rel):
        path = os.path.normpath(os.path.join(WEB_DIR, rel.lstrip("/")))
        if not path.startswith(WEB_DIR) or not os.path.isfile(path):
            self.send_error(404, "not found")
            return
        with open(path, "rb") as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(os.path.splitext(path)[1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return {}

    # ------------------------------------------------------------ GET
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        q = urllib.parse.parse_qs(parsed.query)

        try:
            if route == "/api/health":
                return self._json({"mode": "server", "app": "stock-radar"})

            if route == "/api/state":
                days = int(q.get("days", ["7"])[0])
                return self._json(service.state(days=days))

            if route == "/api/feed":
                kinds = q.get("kind", [""])[0]
                payload = service.feed(
                    stock_code=q.get("stock", [""])[0] or None,
                    kinds=[kinds] if kinds in ("ann", "news", "report") else None,
                    days=int(q.get("days", ["0"])[0]) or None,
                    unread_only=q.get("unread", ["0"])[0] == "1",
                    min_level=int(q.get("min_level", ["0"])[0]),
                    limit=int(q.get("limit", ["300"])[0]),
                )
                return self._json({"items": payload})

            if route == "/api/progress":
                return self._json(service.progress())

            if route == "/api/search":
                kw = q.get("q", [""])[0]
                return self._json({"results": sources.search_stocks(kw, limit=8)})

            if route == "/api/digest":
                days = int(q.get("days", ["1"])[0])
                return self._json(service.digest(days=days))

            if route in ("/", "/index.html"):
                return self._file("index.html")
            if route.startswith("/"):
                return self._file(route)
            self.send_error(404)
        except Exception as exc:
            self._json({"error": str(exc)}, status=500)

    # ------------------------------------------------------------ POST
    def do_POST(self):
        route = urllib.parse.urlparse(self.path).path
        body = self._body()
        try:
            if route == "/api/refresh":
                started = service.refresh_async()
                return self._json({"started": started})

            if route == "/api/watchlist":
                action = body.get("action")
                if action == "add":
                    ok, msg, stock = service.add_stock(body.get("query", ""))
                    return self._json({"ok": ok, "message": msg, "stock": stock})
                if action == "remove":
                    service.remove_stock(body.get("code", ""))
                    return self._json({"ok": True})
                return self._json({"ok": False, "message": "未知操作"}, status=400)

            if route == "/api/seen":
                ids = body.get("ids")
                service.mark_seen(body.get("stock") or None, ids)
                return self._json({"ok": True})

            self.send_error(404)
        except Exception as exc:
            self._json({"error": str(exc)}, status=500)


def pick_port(preferred):
    for port in [preferred] + list(range(preferred + 1, preferred + 12)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("找不到可用端口")


def main():
    ap = argparse.ArgumentParser(description="自选股雷达")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    db.init()
    port = pick_port(args.port)
    url = "http://127.0.0.1:%d" % port

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True

    print("=" * 56)
    print(" 自选股雷达已启动：%s" % url)
    print(" 关闭这个窗口即可停止。")
    print("=" * 56)

    if db.list_stocks():
        last = db.get_meta("last_refresh")
        stale = True
        if last:
            try:
                stale = (time.time() - time.mktime(
                    time.strptime(last, "%Y-%m-%d %H:%M:%S"))) > 1200
            except Exception:
                stale = True
        if stale:
            print("数据超过 20 分钟，正在后台刷新……")
            threading.Thread(target=service.refresh, daemon=True).start()

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        srv.server_close()


if __name__ == "__main__":
    sys.exit(main())
