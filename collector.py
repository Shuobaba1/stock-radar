# -*- coding: utf-8 -*-
"""静态采集器：抓一遍自选股的公告/资讯/研报，输出 web/data/feed.json。

GitHub Actions 每小时跑一次；本地也能直接跑：

    python collector.py

环境变量（都可选）：
    WATCHLIST          JSON 字符串的自选股，优先于 config/watchlist.json
    DEEPSEEK_API_KEY   有值时，对重点公告生成一句话解读
    DEEPSEEK_MODEL     默认 deepseek-chat

设计取舍：
  * 不写数据库。每次输出一份完整快照，前端只读它，Actions 把文件提交回仓库。
  * AI 解读按条目 uid 缓存在 web/data/summaries.json，重复运行不重复计费。
  * 单个源失败只记录 warning，不影响其它股票和源。
"""
import calendar
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from core import rules, sources

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "config", "watchlist.json")
OUT_DIR = os.path.join(BASE, "web", "data")
FEED_PATH = os.path.join(OUT_DIR, "feed.json")
SUMMARY_PATH = os.path.join(OUT_DIR, "summaries.json")

ANN_DAYS = 30
NEWS_DAYS = 14
REPORT_DAYS = 180

AI_MAX_PER_RUN = 20          # 单次最多新增几条 AI 解读，控制成本
AI_FRESH_HOURS = 72          # 只解读近三天内的重点公告
AI_MODEL = os.environ.get("DEEPSEEK_MODEL") or "deepseek-chat"
AI_ENDPOINT = "https://api.deepseek.com/chat/completions"


# ------------------------------------------------------------------ 配置
def load_watchlist():
    raw = (os.environ.get("WATCHLIST") or "").strip()
    if raw:
        data = json.loads(raw)
    else:
        with open(CONFIG, encoding="utf-8") as fh:
            data = json.load(fh)

    out, seen = [], set()
    for row in data or []:
        if isinstance(row, str):
            row = {"code": row}
        code = str(row.get("code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        market = (row.get("market") or "A").upper()
        name = (row.get("name") or "").strip()
        if not name:
            name = _guess_name(code, market)
        item = {"code": code, "name": name or code, "market": market}
        if row.get("org_id"):
            item["org_id"] = row["org_id"]
        out.append(item)
    return out


def _guess_name(code, market):
    try:
        hits = sources.search_stocks(code, limit=5)
    except Exception:
        return code
    for hit in hits:
        if hit["code"] == code:
            return hit["name"]
    return hits[0]["name"] if hits else code


# ------------------------------------------------------------------ 抓取
def fetch_stock(stock):
    code, market, name = stock["code"], stock["market"], stock["name"]
    items, warnings = [], []

    if market == "A":
        try:
            org_id = stock.get("org_id") or sources.cninfo_org_id(code)
            items.extend(sources.a_share_announcements(code, org_id, days=ANN_DAYS))
        except Exception as exc:
            warnings.append("%s 公告: %s" % (name, exc))
    else:
        try:
            items.extend(sources.hk_announcements(code, days=ANN_DAYS))
        except Exception as exc:
            warnings.append("%s 港股公告: %s" % (name, exc))

    try:
        items.extend(sources.stock_news(code, name))
    except Exception as exc:
        warnings.append("%s 资讯: %s" % (name, exc))

    if market == "A":
        try:
            items.extend(sources.stock_reports(code, days=REPORT_DAYS))
        except Exception as exc:
            warnings.append("%s 研报: %s" % (name, exc))

    for it in items:
        level, tags = rules.classify(it["title"], it["kind"])
        it["level"] = level
        it["tags"] = tags
        it["stock_code"] = code
        it["uid"] = "%s:%s:%s" % (code, it["kind"], it["ext_id"])
    return items, warnings


def collect(stocks):
    """并发抓取，返回 (items, warnings)。"""
    merged, warnings = {}, []
    if not stocks:
        return merged, warnings

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fetch_stock, s): s for s in stocks}
        for fut in as_completed(futures):
            stock = futures[fut]
            try:
                items, warns = fut.result()
            except Exception as exc:
                warnings.append("%s: %s" % (stock["name"], exc))
                continue
            warnings.extend(warns)
            for it in items:
                merged[it["uid"]] = it
    return merged, warnings


# ------------------------------------------------------------------ AI
def ai_enabled():
    return bool((os.environ.get("DEEPSEEK_API_KEY") or "").strip())


def load_summaries():
    try:
        with open(SUMMARY_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_summaries(cache):
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(SUMMARY_PATH, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=1, sort_keys=True)


def _extract_json(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


def ask_ai(stock_name, title):
    payload = {
        "model": AI_MODEL,
        "messages": [
            {"role": "system",
             "content": "你是严谨的财经资讯编辑，只根据给定标题判断，不臆测细节。"},
            {"role": "user",
             "content": "公司：%s\n公告标题：%s\n\n"
                        "判断它对股价的潜在影响，并用不超过 40 字写清关键点。\n"
                        "只输出 JSON：{\"side\":\"利好\"|\"利空\"|\"中性\",\"note\":\"...\"}" %
                        (stock_name, title)},
        ],
        "temperature": 0.2,
        "max_tokens": 160,
    }
    req = urllib.request.Request(
        AI_ENDPOINT,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer %s" % (os.environ.get("DEEPSEEK_API_KEY") or "").strip(),
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8", "replace"))
    text = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    data = _extract_json(text)
    if not data:
        return None
    side = str(data.get("side") or "").strip()
    note = str(data.get("note") or "").strip()
    if side not in ("利好", "利空", "中性") or not note:
        return None
    return {"side": side, "note": note[:80]}


def enrich_ai(items, stocks, summaries):
    """给重点公告补一句话解读，返回本次新增条数。"""
    if not ai_enabled():
        return 0

    name_of = {s["code"]: s["name"] for s in stocks}
    cutoff = time.time() - AI_FRESH_HOURS * 3600
    candidates = []
    for it in items.values():
        if it["level"] < 2 or it["kind"] != "ann":
            continue
        if it["uid"] in summaries:
            continue
        if _parse_ts(it.get("published_at")) < cutoff:
            continue
        candidates.append(it)

    candidates.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    added = 0
    for it in candidates[:AI_MAX_PER_RUN]:
        try:
            result = ask_ai(name_of.get(it["stock_code"], it["stock_code"]), it["title"])
        except Exception as exc:
            print("  ! AI 失败: %s" % exc, file=sys.stderr)
            continue
        if result:
            summaries[it["uid"]] = result
            added += 1
        time.sleep(0.2)
    return added


def _parse_ts(text):
    """把东八区时间字符串转成 epoch；不用 mktime，避免受运行机器时区影响。"""
    try:
        return calendar.timegm(time.strptime(str(text)[:19], "%Y-%m-%d %H:%M:%S")) - sources.CN_OFFSET
    except Exception:
        return 0.0


# ------------------------------------------------------------------ 输出
def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    stocks = load_watchlist()
    print("自选：%d 只" % len(stocks))
    if not stocks:
        print("config/watchlist.json 是空的，先加几只股票。")

    items, warnings = collect(stocks)
    print("抓到条目：%d" % len(items))

    summaries = load_summaries()
    new_ai = enrich_ai(items, stocks, summaries)
    if new_ai:
        save_summaries(summaries)
        print("新增 AI 解读：%d" % new_ai)

    quotes = {}
    try:
        quotes = sources.get_quotes([{"code": s["code"], "market": s["market"]} for s in stocks])
    except Exception as exc:
        warnings.append("行情: %s" % exc)
    rows = []
    for s in stocks:
        q = quotes.get(s["code"]) or {}
        rows.append({
            "code": s["code"], "name": s["name"], "market": s["market"],
            "price": q.get("price"), "change_pct": q.get("change_pct"),
        })

    out_items = []
    for it in items.values():
        row = {
            "uid": it["uid"],
            "stock_code": it["stock_code"],
            "kind": it["kind"],
            "title": it["title"],
            "source": it.get("source") or "",
            "url": it.get("url") or "",
            "pdf": it.get("pdf") or "",
            "published_at": it.get("published_at") or "",
            "level": it.get("level", 0),
            "tags": it.get("tags") or [],
        }
        ai = summaries.get(it["uid"])
        if ai:
            row["ai"] = ai
        out_items.append(row)

    out_items.sort(key=lambda r: (r["published_at"], r["uid"]), reverse=True)

    feed = {
        "generated_at": sources.cn_time("%Y-%m-%d %H:%M:%S"),
        "timezone": "Asia/Shanghai",
        "window": {"announcement_days": ANN_DAYS, "news_days": NEWS_DAYS,
                   "report_days": REPORT_DAYS},
        "ai_enabled": ai_enabled(),
        "stocks": rows,
        "items": out_items,
        "warnings": warnings[:20],
    }

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(FEED_PATH, "w", encoding="utf-8") as fh:
        json.dump(feed, fh, ensure_ascii=False, indent=1)

    print("写出：%s（%d 条，%d 处告警）" % (FEED_PATH, len(out_items), len(warnings)))
    if warnings:
        for w in warnings[:5]:
            print("  - %s" % w, file=sys.stderr)


if __name__ == "__main__":
    main()
