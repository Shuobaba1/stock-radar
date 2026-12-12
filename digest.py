# -*- coding: utf-8 -*-
"""生成「每日摘要」Markdown 文本，供定时任务或手动查看。

用法：
    python digest.py              # 近 1 天
    python digest.py --days 3     # 近 3 天
    python digest.py --json       # 机器可读
    python digest.py --refresh    # 先抓取再出摘要（定时任务用这个）
"""
import argparse
import io
import json
import sys

from core import db, service

KIND_SIGN = {2: "★★", 1: "★", 0: ""}


def _line(item):
    tags = [t for t in (item.get("tags") or "").split(",") if t]
    bits = [item.get("published_at", "")[5:16], item.get("source") or ""]
    if tags:
        bits.append("/".join(tags[:2]))
    link = item.get("url") or item.get("pdf") or ""
    title = item["title"]
    head = "[%s](%s)" % (title, link) if link else title
    return "- %s　%s" % (head, " · ".join(b for b in bits if b))


def build_markdown(days=1):
    data = service.digest(days=days)
    stocks = data["stocks"]
    out = []
    out.append("# 自选股雷达 · 摘要（近 %d 天）" % days)
    out.append("")
    out.append("数据更新时间：%s　窗口起点：%s" %
               (data.get("last_refresh") or "未知", data.get("since")))
    out.append("")

    if not stocks:
        out.append("> 这个窗口内，自选股没有新的公告或资讯。")
        return "\n".join(out)

    total_imp = sum(len(s["important"]) for s in stocks)
    out.append("**%d 只自选有更新，其中 %d 条重点公告。**" % (len(stocks), total_imp))
    out.append("")

    for s in stocks:
        out.append("## %s（%s）" % (s["name"], s["code"]))
        out.append("")
        if s["important"]:
            out.append("**重点公告**")
            out.append("")
            out.extend(_line(a) for a in s["important"])
            out.append("")
        other = [a for a in s["announcements"] if a["level"] < 2]
        if other:
            out.append("**其他公告（%d）**" % len(other))
            out.append("")
            out.extend(_line(a) for a in other[:6])
            out.append("")
        if s["news"]:
            out.append("**资讯**")
            out.append("")
            out.extend(_line(n) for n in s["news"])
            out.append("")
        if s["reports"]:
            out.append("**研报**")
            out.append("")
            out.extend(_line(r) for r in s["reports"])
            out.append("")

    return "\n".join(out).rstrip() + "\n"


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=1)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    db.init()
    if args.refresh:
        service.refresh()

    if args.json:
        print(json.dumps(service.digest(days=args.days), ensure_ascii=False, indent=2))
    else:
        print(build_markdown(days=args.days))


if __name__ == "__main__":
    main()
