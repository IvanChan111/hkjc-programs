#!/usr/bin/env python3
"""收集星島頭條馬經文章（晨操動態：內圈捕影/沙田早晨/晨光追擊；馬圈快訊）入 CSV。

用法：
    python3 singtao_racing_collect.py [輸出目錄] [--limit 20] [--delay 2] [--full]

--full：加 content_full 全文欄，輸出 singtao_racing_full_YYYYMMDD.csv。
全文版只供個人閱讀，唔好上載公開 repo 或轉載（版權）。
唔加 --full 時 content_full 留空，輸出短摘版，可公開分享。

來源：香港星島頭條 stheadline.com，晨操動態 /trackwork/、馬圈快訊 /realtime-racing/。
--limit 係每個分類上限。
程式先爬分類列表頁攞文章連結，再逐篇攞標題/日期/分類，
提及馬名由標題同小標題嘅「」抽取，要點摘要只取 meta description
頭 100 字短摘，唔全文複製（版權限制）。
輸出 singtao_racing_YYYYMMDD.csv（BOM），以連結去重 append。
節制頻率：請求間隔預設 2 秒，篇數上限預設 20。
只用 Python 標準庫。
"""
import csv
import html as htmlmod
import re
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, unquote, quote

BASE = "https://www.stheadline.com"
# 分類列表：晨操動態、馬圈快訊
LISTING_PAGES = ["/trackwork", "/realtime-racing"]
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal research)"}
COLUMNS = ["date", "title", "url", "category", "column",
           "horses_mentioned", "summary_short", "content_full", "collected_at"]


def fetch(url):
    url = quote(url, safe=":/?&=%#")
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def article_links(listing_html):
    links = []
    for href in re.findall(r'href="([^"]+)"', listing_html):
        url = urljoin(BASE, htmlmod.unescape(href))
        # 文章連結格式 /<分類>/<數字id>/<slug>
        if re.search(r"stheadline\.com/(trackwork|realtime-racing|racing)/\d+/", url):
            url = url.split("?")[0]
            if url not in links:
                links.append(url)
    return links


def meta(html_text, prop):
    m = re.search(
        rf'<meta[^>]+(?:property|name)="{prop}"[^>]+content="([^"]*)"',
        html_text)
    if not m:
        m = re.search(
            rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{prop}"',
            html_text)
    return htmlmod.unescape(m.group(1)).strip() if m else ""


def extract_full(html_text):
    """抽正文純文字：content-body 內段落，清走 script/style/廣告雜訊。

    全文只供個人閱讀，唔好上載公開 repo 或轉載（版權）。
    """
    start = html_text.find('class="content-body')
    body = html_text[start:] if start >= 0 else html_text
    for marker in ("hit-articles", "相關文章", "inarticlebanner"):
        idx = body.find(marker)
        if idx > 0:
            body = body[:idx]
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", body, flags=re.S | re.I)
    paras = []
    for p in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S):
        text = htmlmod.unescape(re.sub(r"<[^>]+>", "", p)).strip()
        text = re.sub(r"\s+", " ", text)
        if len(text) >= 10 and text not in paras:
            paras.append(text)
    return "\n".join(paras)


def parse_article(url, html_text, full=False):
    title = meta(html_text, "og:title")
    if not title:
        m = re.search(r"<title>([^<]+)</title>", html_text)
        title = htmlmod.unescape(m.group(1)).strip() if m else ""
    title = re.sub(r"\s*[-|]\s*星島.*$", "", title).strip()

    # 日期：發佈時間：15:20 2026-12-31 或 article:published_time
    pub = meta(html_text, "article:published_time")
    m = re.search(r"(\d{4}-\d{2}-\d{2})", pub)
    if not m:
        m = re.search(r"發佈時間[：:]\s*[\d:]+\s*(\d{4}-\d{2}-\d{2})", html_text)
    art_date = m.group(1) if m else ""

    category = ("晨操動態" if "/trackwork/" in url else
                "馬圈快訊" if "/realtime-racing/" in url else "賽馬新聞")
    column = title.split("│")[0].strip() if "│" in title else ""

    # 馬名：標題同小標題入面「」包住嘅短詞
    heads = re.findall(r"<h[12][^>]*>(.*?)</h[12]>", html_text, re.S)
    head_text = title + " " + " ".join(
        re.sub(r"<[^>]+>", "", h) for h in heads)
    horses = []
    for name in re.findall(r"「([^」]{2,8})」", head_text):
        if name not in horses:
            horses.append(name)

    desc = meta(html_text, "description") or meta(html_text, "og:description")
    summary = desc[:100]  # 短摘，唔全文複製

    return {
        "date": art_date,
        "title": title,
        "url": unquote(url),
        "category": category,
        "column": column,
        "horses_mentioned": ";".join(horses),
        "summary_short": summary,
        "content_full": extract_full(html_text) if full else "",
        "collected_at": date.today().isoformat(),
    }


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    limit = 20
    delay = 2.0
    full = "--full" in sys.argv
    for i, a in enumerate(sys.argv):
        if a == "--limit" and i + 1 < len(sys.argv):
            limit = int(sys.argv[i + 1])
        if a == "--delay" and i + 1 < len(sys.argv):
            delay = float(sys.argv[i + 1])
    outdir = Path(args[0]) if args else Path(".")
    outdir.mkdir(parents=True, exist_ok=True)
    prefix = "singtao_racing_full" if full else "singtao_racing"
    outfile = outdir / f"{prefix}_{date.today():%Y%m%d}.csv"

    existing = set()
    if outfile.exists():
        with open(outfile, encoding="utf-8-sig") as f:
            existing = {r["url"] for r in csv.DictReader(f)}

    links = []
    for page in LISTING_PAGES:
        try:
            found = article_links(fetch(BASE + page))
            print(f"{page}: {len(found)} 篇連結")
            for u in found[:limit]:  # --limit 每個分類上限
                if u not in links:
                    links.append(u)
        except Exception as e:
            print(f"{page} 失敗：{e}", file=sys.stderr)
        time.sleep(delay)

    records = []
    for url in links:
        if unquote(url) in existing:
            continue
        try:
            rec = parse_article(url, fetch(url), full=full)
            if rec["title"]:
                records.append(rec)
                print(f"  {rec['date']} {rec['title']}")
        except Exception as e:
            print(f"  失敗 {url}: {e}", file=sys.stderr)
        time.sleep(delay)

    new_file = not outfile.exists()
    with open(outfile, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        writer.writerows(records)
    print(f"新增 {len(records)} 篇，已寫入 {outfile}")
    return 0 if records or existing else 1


if __name__ == "__main__":
    raise SystemExit(main())
