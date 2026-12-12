# -*- coding: utf-8 -*-
"""数据源层。

全部基于公开接口，无需 key：

  行情 / 检索 / 新闻 / 研报 / 港股公告   -> 东方财富
  A 股公告（权威、带 PDF 直链）          -> 巨潮资讯

每个函数只负责“取数 + 归一化”，不做任何存储或业务判断。
统一返回 dict 列表，字段保持一致，方便上层入库。
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
EM_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"

# 数据源面向 A 股/港股，时间一律按东八区输出。
# 本机在东八区时与 time.localtime 等价，但 GitHub Actions 是 UTC，必须固定偏移。
CN_OFFSET = 8 * 3600


def cn_time(fmt, ts=None):
    ts = time.time() if ts is None else ts
    return time.strftime(fmt, time.gmtime(ts + CN_OFFSET))


class SourceError(RuntimeError):
    pass


def _fetch(url, referer=None, data=None, retries=2, timeout=15):
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:  # 网络抖动重试
            last = exc
            time.sleep(0.5 * (attempt + 1))
    raise SourceError("%s: %s" % (url.split("?")[0], last))


def _json(url, **kw):
    return json.loads(_fetch(url, **kw).decode("utf-8", "replace"))


# --------------------------------------------------------------------------
# 检索：名称/代码 -> 股票
# --------------------------------------------------------------------------
_ACCEPTED = {"AStock": "A", "HK": "HK"}
# 港股窝轮/牛熊证：名字形如「腾讯法兴七三购A」
_WARRANT = re.compile(r"[购沽][A-Z]$|[牛熊权轮]$")


def search_stocks(keyword, limit=8):
    """模糊检索 A 股 / 港股标的（已剔除窝轮、牛熊证、人民币柜台）。"""
    keyword = (keyword or "").strip()
    if not keyword:
        return []
    url = ("https://searchapi.eastmoney.com/api/suggest/get?input=%s&type=14&token=%s&count=%d"
           % (urllib.parse.quote(keyword), EM_TOKEN, max(limit * 3, 15)))
    payload = _json(url, referer="https://www.eastmoney.com/")
    rows = ((payload.get("QuotationCodeTable") or {}).get("Data")) or []
    out, seen = [], set()
    for row in rows:
        market = _ACCEPTED.get(row.get("Classify"))
        if not market:
            continue
        code = str(row.get("Code") or "").strip()
        name = str(row.get("Name") or "").strip()
        if not code or code in seen:
            continue
        if market == "HK":
            # 8xxxx 是人民币柜台，与正股重复；窝轮直接不要
            if code.startswith("8") or _WARRANT.search(name):
                continue
        seen.add(code)
        out.append({
            "code": code,
            "name": name or code,
            "market": market,
            "quote_id": row.get("QuoteID"),
            "sec_type": row.get("SecurityTypeName") or "",
        })
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------
# 行情：腾讯批量接口（A 股 / 港股同一个请求，GBK 编码）
# --------------------------------------------------------------------------
def quote_symbol(code, market):
    code = str(code)
    if market == "HK":
        return "hk" + code
    head = code[:1]
    if head in ("5", "6", "9"):
        return "sh" + code
    if head in ("4", "8"):
        return "bj" + code
    return "sz" + code


def get_quotes(stocks):
    """stocks: [{code, market}]，返回 {code: {name, price, change_pct, prev_close}}。"""
    symbols, mapping = [], {}
    for s in stocks or []:
        sym = quote_symbol(s.get("code"), s.get("market"))
        if sym:
            symbols.append(sym)
            mapping[sym] = s.get("code")
    if not symbols:
        return {}

    text = _fetch("https://qt.gtimg.cn/q=" + ",".join(symbols)).decode("gbk", "replace")
    out = {}
    for line in text.split(";"):
        line = line.strip()
        if not line.startswith("v_"):
            continue
        key, _, payload = line.partition("=")
        sym = key[2:].strip()
        code = mapping.get(sym)
        if not code:
            continue
        fields = payload.strip().strip('"').split("~")
        if len(fields) < 33:
            continue
        out[code] = {
            "name": fields[1] or None,
            "price": _num(fields[3]),
            "prev_close": _num(fields[4]),
            "change_pct": _num(fields[32]),
        }
    return out


# --------------------------------------------------------------------------
# A 股公告：巨潮资讯
# --------------------------------------------------------------------------
def cninfo_org_id(code):
    """巨潮的 orgId（如 gssh0600519），查不到返回 None。"""
    body = urllib.parse.urlencode({"keyWord": code, "maxNum": 10}).encode()
    try:
        rows = json.loads(_fetch("http://www.cninfo.com.cn/new/information/topSearch/query",
                                 referer="http://www.cninfo.com.cn/", data=body).decode("utf-8"))
    except Exception:
        return None
    for row in rows or []:
        if str(row.get("code")) == str(code) and row.get("orgId"):
            return row["orgId"]
    return None


def a_share_announcements(code, org_id, days=30, page_size=50):
    """巨潮公告列表，按时间倒序，只保留 days 天内的。"""
    if not org_id:
        org_id = cninfo_org_id(code)
    column = "sse" if str(code)[:1] in ("5", "6", "9") else "szse"
    stock = "%s,%s" % (code, org_id) if org_id else code
    body = urllib.parse.urlencode({
        "pageNum": 1, "pageSize": page_size, "column": column, "tabName": "fulltext",
        "stock": stock, "seDate": "", "searchkey": "", "secid": "", "sortName": "",
        "sortType": "", "isHLtitle": "true",
    }).encode()
    payload = json.loads(_fetch("http://www.cninfo.com.cn/new/hisAnnouncement/query",
                                referer="http://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice",
                                data=body).decode("utf-8"))
    cutoff = time.time() - days * 86400
    out = []
    for row in payload.get("announcements") or []:
        ts = (row.get("announcementTime") or 0) / 1000.0
        if not ts or ts < cutoff:
            continue
        adjunct = row.get("adjunctUrl") or ""
        pdf = ("http://static.cninfo.com.cn/" + adjunct.lstrip("/")) if adjunct else ""
        ann_id = str(row.get("announcementId") or "")
        out.append({
            "kind": "ann",
            "ext_id": "cninfo:%s" % (ann_id or adjunct),
            "title": _clean(row.get("announcementTitle") or ""),
            "source": "巨潮资讯",
            "url": "http://www.cninfo.com.cn/new/disclosure/detail?announcementId=%s&orgId=%s"
                   % (ann_id, org_id or ""),
            "pdf": pdf,
            "published_at": cn_time("%Y-%m-%d %H:%M:%S", ts),
        })
    return out


# --------------------------------------------------------------------------
# 港股公告：东方财富（港交所披露易镜像）
# --------------------------------------------------------------------------
def hk_announcements(code, days=30, page_size=50):
    url = ("https://np-anotice-stock.eastmoney.com/api/security/ann?"
           "sr=-1&page_size=%d&page_index=1&ann_type=H&client_source=web&stock_list=%s"
           % (page_size, code))
    payload = _json(url, referer="https://data.eastmoney.com/")
    cutoff = time.time() - days * 86400
    out = []
    for row in ((payload.get("data") or {}).get("list")) or []:
        published = str(row.get("notice_date") or "")[:19]
        if published and _parse_ts(published) < cutoff:
            continue
        art = str(row.get("art_code") or "")
        out.append({
            "kind": "ann",
            "ext_id": "em_hk:%s" % art,
            "title": _clean(row.get("title") or ""),
            "source": "港交所",
            "url": "https://data.eastmoney.com/notices/detail/%s/%s.html" % (code, art),
            "pdf": "https://pdf.dfcfw.com/pdf/H2_%s_1.pdf" % art if art else "",
            "published_at": published,
        })
    return out


# --------------------------------------------------------------------------
# 资讯：东方财富全文检索（带相关性过滤）
# --------------------------------------------------------------------------
_SUFFIX = ("控股", "集团", "股份", "有限公司", "国际", "科技")


def _aliases(name, code):
    """从股票全称里推出用于标题匹配的别名，避免检索结果全是同板块杂讯。"""
    name = (name or "").strip()
    keys = {name}
    for suf in _SUFFIX:
        if name.endswith(suf) and len(name) - len(suf) >= 2:
            keys.add(name[: -len(suf)])
    keys.add(str(code).lstrip("0") or str(code))
    keys.add(str(code))
    return [k for k in keys if k and len(k) >= 2]


def stock_news(code, name, page_size=20):
    param = {
        "uid": "", "keyword": name, "type": ["cmsArticleWebOld"],
        "client": "web", "clientType": "web", "clientVersion": "curr",
        "param": {"cmsArticleWebOld": {
            "searchScope": "default", "sort": "time", "pageIndex": 1,
            "pageSize": page_size, "preTag": "<em>", "postTag": "</em>"}},
    }
    url = ("https://search-api-web.eastmoney.com/search/jsonp?cb=cb&param=%s"
           % urllib.parse.quote(json.dumps(param, ensure_ascii=False)))
    text = _fetch(url, referer="https://so.eastmoney.com/").decode("utf-8", "replace")
    match = re.search(r"cb\((.*)\)\s*;?\s*$", text.strip(), re.S)
    try:
        payload = json.loads(match.group(1) if match else text)
    except ValueError:
        return []

    keys = _aliases(name, code)
    out, seen = [], set()
    for row in (payload.get("result") or {}).get("cmsArticleWebOld") or []:
        title = _clean(re.sub(r"</?em>", "", row.get("title") or ""))
        link = (row.get("url") or "").strip()
        if not title or not link or link in seen:
            continue
        # 只按标题判断相关性：正文摘要里几乎必然出现公司名，会把同板块杂讯全带进来
        if not any(k in title for k in keys):
            continue
        seen.add(link)
        out.append({
            "kind": "news",
            "ext_id": "em_news:%s" % link,
            "title": title,
            "source": row.get("mediaName") or "东方财富",
            "url": link,
            "pdf": "",
            "published_at": str(row.get("date") or "")[:19],
        })
    return out


# --------------------------------------------------------------------------
# 研报（仅 A 股）
# --------------------------------------------------------------------------
def stock_reports(code, days=120, page_size=15):
    today = cn_time("%Y-%m-%d")
    begin = cn_time("%Y-%m-%d", time.time() - days * 86400)
    url = ("https://reportapi.eastmoney.com/report/list?cb=&industryCode=*&pageSize=%d"
           "&industry=*&rating=&ratingChange=&beginTime=%s&endTime=%s&pageNo=1"
           "&fields=&qType=0&orgCode=&code=%s&rcode=&p=1&pageNum=1"
           % (page_size, begin, today, code))
    payload = _json(url, referer="https://data.eastmoney.com/")
    out = []
    for row in payload.get("data") or []:
        info = str(row.get("infoCode") or "")
        out.append({
            "kind": "report",
            "ext_id": "em_report:%s" % (info or row.get("title")),
            "title": _clean(row.get("title") or ""),
            "source": row.get("orgSName") or "研报",
            "url": "https://data.eastmoney.com/report/info/%s.html" % info if info else "",
            "pdf": "https://pdf.dfcfw.com/pdf/H3_%s_1.pdf" % info if info else "",
            "published_at": str(row.get("publishDate") or "")[:19],
        })
    return out


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _parse_ts(text):
    try:
        return time.mktime(time.strptime(text[:19], "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return 0.0
