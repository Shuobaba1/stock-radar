# -*- coding: utf-8 -*-
"""业务层：抓取编排、重要度标注、看板与摘要所需的数据组装。"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import db, rules, sources

ANN_DAYS = 30      # 公告回看窗口
NEWS_DAYS = 14     # 资讯回看窗口
REPORT_DAYS = 180

_progress = {
    "running": False, "done": 0, "total": 0, "current": "",
    "started_at": None, "finished_at": None, "errors": [], "added": 0,
}
_progress_lock = threading.Lock()


def progress():
    with _progress_lock:
        return dict(_progress)


# ------------------------------------------------------------------ 自选股
def add_stock(keyword):
    """按名称/代码添加。返回 (ok, message, stock)。"""
    keyword = (keyword or "").strip()
    if not keyword:
        return False, "请输入股票名称或代码", None

    hits = sources.search_stocks(keyword)
    if not hits:
        return False, "没有找到「%s」" % keyword, None

    # 完全同名/同码优先，否则取第一个
    chosen = hits[0]
    for h in hits:
        if h["code"] == keyword or h["name"] == keyword:
            chosen = h
            break

    org_id = None
    if chosen["market"] == "A":
        org_id = sources.cninfo_org_id(chosen["code"])

    created = db.add_stock(chosen["code"], chosen["name"], chosen["market"],
                           chosen.get("quote_id"), org_id)
    if not created:
        return False, "%s 已在自选里" % chosen["name"], None
    _spawn_refresh_for(chosen["code"])
    return True, "已添加 %s（%s）" % (chosen["name"], chosen["code"]), chosen


def remove_stock(code):
    db.remove_stock(code)


def _spawn_refresh_for(code):
    """新增股票后只抓它自己，不阻塞界面。"""
    def run():
        stock = next((s for s in db.list_stocks() if s["code"] == code), None)
        if stock:
            _fetch_one(stock)
            db.set_meta("last_refresh", db.now())
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ 抓取
def _fetch_one(stock):
    """抓单只股票的公告/资讯/研报，入库。返回新增条数。"""
    code, market, name = stock["code"], stock["market"], stock["name"]
    items, errors = [], []

    # 公告
    try:
        if market == "A":
            org_id = stock.get("org_id") or sources.cninfo_org_id(code)
            if not stock.get("org_id") and org_id:
                db.update_stock_meta(code, org_id=org_id)
            items.extend(sources.a_share_announcements(code, org_id, days=ANN_DAYS))
        else:
            items.extend(sources.hk_announcements(code, days=ANN_DAYS))
    except Exception as exc:
        errors.append("%s 公告: %s" % (name, exc))

    # 资讯
    try:
        items.extend(sources.stock_news(code, name))
    except Exception as exc:
        errors.append("%s 资讯: %s" % (name, exc))

    # 研报（仅 A 股）
    if market == "A":
        try:
            items.extend(sources.stock_reports(code, days=REPORT_DAYS))
        except Exception as exc:
            errors.append("%s 研报: %s" % (name, exc))

    for it in items:
        it["level"], it["tags"] = rules.classify(it["title"], it["kind"])
        it["tags"] = ",".join(it["tags"])

    return db.upsert_items(code, items), errors


def refresh(days=None):
    """全量刷新（阻塞）。由服务端放到后台线程里调用。"""
    with _progress_lock:
        if _progress["running"]:
            return
        _progress.update({"running": True, "done": 0, "total": 0, "current": "",
                          "started_at": db.now(), "finished_at": None,
                          "errors": [], "added": 0})
    stocks = db.list_stocks()
    total = len(stocks)
    with _progress_lock:
        _progress["total"] = total

    added = 0
    if total:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(_fetch_one, s): s for s in stocks}
            for fut in as_completed(futures):
                stock = futures[fut]
                try:
                    n, errors = fut.result()
                    added += n
                except Exception as exc:
                    errors = ["%s: %s" % (stock["name"], exc)]
                    n = 0
                with _progress_lock:
                    _progress["done"] += 1
                    _progress["current"] = stock["name"]
                    _progress["added"] = added
                    _progress["errors"].extend(errors)

    db.set_meta("last_refresh", db.now())
    with _progress_lock:
        _progress["running"] = False
        _progress["finished_at"] = db.now()
        _progress["current"] = ""


def refresh_async():
    with _progress_lock:
        if _progress["running"]:
            return False
    threading.Thread(target=refresh, daemon=True).start()
    return True


# ------------------------------------------------------------------ 看板数据
def state(days=7):
    stocks = db.list_stocks()
    quotes = {}
    try:
        quotes = sources.get_quotes([{"code": s["code"], "market": s["market"]} for s in stocks])
    except Exception:
        pass

    unread = db.unread_counts()
    counts = db.item_counts(days=days)

    out = []
    for s in stocks:
        q = quotes.get(s["code"]) or {}
        u = unread.get(s["code"], {})
        c = counts.get(s["code"], {})
        out.append({
            "code": s["code"], "name": s["name"], "market": s["market"],
            "price": q.get("price"), "change_pct": q.get("change_pct"),
            "unread": sum(u.values()),
            "unread_ann": u.get("ann", 0),
            "unread_news": u.get("news", 0),
            "count_ann": c.get("ann", 0),
            "count_news": c.get("news", 0),
            "count_report": c.get("report", 0),
        })
    return {
        "stocks": out,
        "last_refresh": db.get_meta("last_refresh"),
        "refreshing": progress()["running"],
        "total_unread": sum(x["unread"] for x in out),
    }


def feed(stock_code=None, kinds=None, days=None, unread_only=False,
         min_level=0, limit=300):
    rows = db.query_items(stock_code=stock_code, kinds=kinds, days=days,
                          unread_only=unread_only, min_level=min_level, limit=limit)
    for r in rows:
        r["tags"] = [t for t in (r.get("tags") or "").split(",") if t]
        r["seen"] = bool(r.get("seen"))
    return rows


def mark_seen(stock_code=None, item_ids=None):
    db.mark_seen(stock_code=stock_code, item_ids=item_ids)


# ------------------------------------------------------------------ 摘要
def digest(days=1, per_stock_news=3):
    """给定时任务用的结构化摘要数据。"""
    stocks = db.list_stocks()
    since = time.strftime("%Y-%m-%d %H:%M:%S",
                          time.localtime(time.time() - days * 86400))
    result = []
    for s in stocks:
        anns = [r for r in db.query_items(stock_code=s["code"], kinds=["ann"], limit=200)
                if (r.get("published_at") or "") >= since]
        news = [r for r in db.query_items(stock_code=s["code"], kinds=["news"], limit=100)
                if (r.get("published_at") or "") >= since]
        reports = [r for r in db.query_items(stock_code=s["code"], kinds=["report"], limit=50)
                   if (r.get("published_at") or "") >= since]
        important = [a for a in anns if a["level"] >= 2]
        if not (anns or news or reports):
            continue
        result.append({
            "code": s["code"], "name": s["name"], "market": s["market"],
            "announcements": anns,
            "important": important,
            "news": news[:per_stock_news],
            "reports": reports[:2],
        })
    return {"since": since, "stocks": result,
            "last_refresh": db.get_meta("last_refresh")}
