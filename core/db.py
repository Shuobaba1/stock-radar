# -*- coding: utf-8 -*-
"""SQLite 存储层：自选股、资讯条目、未读状态、元信息。"""
import os
import sqlite3
import threading
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "watch.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS stocks (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    market      TEXT NOT NULL,          -- 'A' | 'HK'
    quote_id    TEXT,
    org_id      TEXT,                   -- 巨潮 orgId，仅 A 股
    sort        INTEGER DEFAULT 0,
    added_at    TEXT
);

CREATE TABLE IF NOT EXISTS items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code   TEXT NOT NULL,
    kind         TEXT NOT NULL,         -- 'ann' | 'news' | 'report'
    ext_id       TEXT NOT NULL,
    title        TEXT NOT NULL,
    source       TEXT,
    url          TEXT,
    pdf          TEXT,
    published_at TEXT,
    fetched_at   TEXT,
    level        INTEGER DEFAULT 0,     -- 0 常规 / 1 关注 / 2 重点
    tags         TEXT,                  -- 逗号分隔的命中类目
    seen         INTEGER DEFAULT 0,
    UNIQUE(stock_code, kind, ext_id)
);

CREATE INDEX IF NOT EXISTS idx_items_stock ON items(stock_code, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_items_time  ON items(published_at DESC);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

_lock = threading.Lock()


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init():
    with connect() as conn:
        conn.executescript(SCHEMA)


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 自选股
def list_stocks():
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM stocks ORDER BY sort, added_at, code").fetchall()
    return [dict(r) for r in rows]


def add_stock(code, name, market, quote_id=None, org_id=None):
    with _lock, connect() as conn:
        if conn.execute("SELECT 1 FROM stocks WHERE code=?", (code,)).fetchone():
            return False
        order = conn.execute("SELECT COALESCE(MAX(sort),0)+1 FROM stocks").fetchone()[0]
        conn.execute(
            "INSERT INTO stocks(code,name,market,quote_id,org_id,sort,added_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (code, name, market, quote_id, org_id, order, now()))
    return True


def remove_stock(code):
    with _lock, connect() as conn:
        conn.execute("DELETE FROM stocks WHERE code=?", (code,))
        conn.execute("DELETE FROM items WHERE stock_code=?", (code,))


def update_stock_meta(code, **fields):
    allowed = {k: v for k, v in fields.items() if k in ("name", "quote_id", "org_id", "market")}
    if not allowed:
        return
    sql = "UPDATE stocks SET " + ",".join("%s=?" % k for k in allowed) + " WHERE code=?"
    with _lock, connect() as conn:
        conn.execute(sql, list(allowed.values()) + [code])


# ---------------------------------------------------------------- 条目
def upsert_items(stock_code, items):
    """批量入库，返回新增条数（已存在的不覆盖标题，只刷新 level/url）。"""
    added = 0
    stamp = now()
    with _lock, connect() as conn:
        for it in items:
            cur = conn.execute(
                "INSERT OR IGNORE INTO items"
                "(stock_code,kind,ext_id,title,source,url,pdf,published_at,fetched_at,level,tags)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (stock_code, it["kind"], it["ext_id"], it["title"], it.get("source"),
                 it.get("url"), it.get("pdf"), it.get("published_at"), stamp,
                 it.get("level", 0), it.get("tags")))
            if cur.rowcount:
                added += 1
            else:
                conn.execute(
                    "UPDATE items SET level=?, tags=?, source=?, url=?, pdf=?"
                    " WHERE stock_code=? AND kind=? AND ext_id=?",
                    (it.get("level", 0), it.get("tags"), it.get("source"),
                     it.get("url"), it.get("pdf"), stock_code, it["kind"], it["ext_id"]))
    return added


def query_items(stock_code=None, kinds=None, days=None, unread_only=False,
                min_level=0, limit=300):
    sql = ["SELECT i.*, s.name AS stock_name, s.market AS stock_market FROM items i",
           "LEFT JOIN stocks s ON s.code = i.stock_code WHERE 1=1"]
    args = []
    if stock_code:
        sql.append("AND i.stock_code=?")
        args.append(stock_code)
    if kinds:
        sql.append("AND i.kind IN (%s)" % ",".join("?" * len(kinds)))
        args.extend(kinds)
    if days:
        sql.append("AND i.published_at >= ?")
        args.append(time.strftime("%Y-%m-%d %H:%M:%S",
                                  time.localtime(time.time() - days * 86400)))
    if unread_only:
        sql.append("AND i.seen=0")
    if min_level:
        sql.append("AND i.level >= ?")
        args.append(min_level)
    sql.append("ORDER BY i.published_at DESC, i.id DESC LIMIT ?")
    args.append(limit)
    with connect() as conn:
        rows = conn.execute(" ".join(sql), args).fetchall()
    return [dict(r) for r in rows]


def unread_counts():
    """{code: {'ann': n, 'news': n, 'report': n}}"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT stock_code, kind, COUNT(*) AS n FROM items"
            " WHERE seen=0 GROUP BY stock_code, kind").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["stock_code"], {})[r["kind"]] = r["n"]
    return out


def item_counts(days=7):
    with connect() as conn:
        rows = conn.execute(
            "SELECT stock_code, kind, COUNT(*) AS n FROM items"
            " WHERE published_at >= ? GROUP BY stock_code, kind",
            (time.strftime("%Y-%m-%d %H:%M:%S",
                           time.localtime(time.time() - days * 86400)),)).fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["stock_code"], {})[r["kind"]] = r["n"]
    return out


def mark_seen(stock_code=None, item_ids=None):
    with _lock, connect() as conn:
        if item_ids:
            conn.execute("UPDATE items SET seen=1 WHERE id IN (%s)"
                         % ",".join("?" * len(item_ids)), list(item_ids))
        elif stock_code:
            conn.execute("UPDATE items SET seen=1 WHERE stock_code=? AND seen=0", (stock_code,))
        else:
            conn.execute("UPDATE items SET seen=1 WHERE seen=0")


# ---------------------------------------------------------------- 元信息
def get_meta(key, default=None):
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(key, value):
    with _lock, connect() as conn:
        conn.execute("INSERT INTO meta(key,value) VALUES(?,?)"
                     " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, str(value)))
