#!/usr/bin/env python3
"""爬 HKJC「上仗備忘」表格入 CSV。

用法：
    python3 hkjc_last_run_reminder.py [輸出目錄]

預設輸出去當前目錄，檔名 hkjc_last_run_reminder_YYYYMMDD.csv
（日期取頁面賽日，取唔到就用今日）。
CSV 用 utf-8-sig（BOM），Excel 開中文唔亂碼。
只用 Python 標準庫。

原理：頁面係 Next.js，表格原始 TSV 數據嵌喺頁面 payload 入面，
程式抽出 TSV 再轉 CSV，唔使瀏覽器。
舊數據檔 last-run-reminder-data-chi.txt 已停更（停留2025年），唔好用。

注意：頁面只節錄賽日精選馬匹，唔係全場；
備忘由數據供應商分析員撰寫，唔係馬會官方資訊。
"""
import csv
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

URL = "https://racing.hkjc.com/zh-hk/local/page/last-run-reminder"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal research)"}

COLUMNS = [
    "race_no", "horse_no", "horse_name", "brand_no",
    "last_race_date", "last_race_no", "last_race_index",
    "venue", "track_course", "class", "distance_m", "draw",
    "running_position", "width", "last_run_comment",
    "meeting_date", "page_updated",
]


def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def extract_tsv(html):
    """由 Next.js payload 抽出 TSV 數據塊。"""
    marker = "場次\\t馬匹編號\\t馬名"
    start = html.find(marker)
    if start < 0:
        raise ValueError("搵唔到 TSV 數據塊，頁面結構可能改咗")
    end = html.find('"])', start)
    block = html[start:end if end > start else None]
    # payload 入面 tab/newline 係跳脫形式，還原
    block = block.replace("\\t", "\t").replace("\\r\\n", "\n") \
                 .replace("\\n", "\n").replace('\\"', '"')
    return block


def parse(html):
    # TSV 尾行有賽日同更新時間：01/01/2027\t31/12/2026 12:00
    m = re.search(r"(\d{2}/\d{2}/\d{4})\\t(\d{2}/\d{2}/\d{4} \d{2}:\d{2})", html)
    meeting_date = m.group(1) if m else ""
    page_updated = m.group(2) if m else ""

    lines = [ln for ln in extract_tsv(html).splitlines() if ln.strip()]
    records = []
    for ln in lines[1:]:  # 第一行表頭
        f = ln.split("\t")
        if len(f) < 24 or not f[0].strip().isdigit():
            continue
        # 欄位：場次 馬匹編號 馬名 烙號 賽事日期 場次 馬場 賽道 班次
        # 路程 檔位 走位6..1 疊數6..1 備忘 highlight
        last_no = last_index = ""
        m = re.match(r"(\d+)\s*\((\d+)\)", f[5].strip())
        if m:
            last_no, last_index = m.groups()
        running = " ".join(x for x in f[11:17] if x.strip() not in ("", "-"))
        width = " ".join(x for x in f[17:23] if x.strip() not in ("", "-"))
        records.append({
            "race_no": f[0].strip(),
            "horse_no": f[1].strip(),
            "horse_name": f[2].strip(),
            "brand_no": f[3].strip(),
            "last_race_date": f[4].strip(),
            "last_race_no": last_no,
            "last_race_index": last_index,
            "venue": f[6].strip(),
            "track_course": f[7].strip(),
            "class": f[8].strip(),
            "distance_m": f[9].strip(),
            "draw": f[10].strip(),
            "running_position": running,
            "width": width,
            "last_run_comment": f[23].strip(),
            "meeting_date": meeting_date,
            "page_updated": page_updated,
        })
    return records, meeting_date, page_updated


def main():
    outdir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        records, meeting_date, page_updated = parse(fetch(URL))
    except Exception as e:
        print(f"失敗：{e}", file=sys.stderr)
        return 1
    if not records:
        print("爬唔到數據行，頁面結構可能改咗，請檢查。", file=sys.stderr)
        return 1
    if meeting_date:
        d, m, y = meeting_date.split("/")
        stamp = f"{y}{m}{d}"
    else:
        stamp = date.today().strftime("%Y%m%d")
    outfile = outdir / f"hkjc_last_run_reminder_{stamp}.csv"
    with open(outfile, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(records)
    print(f"賽日 {meeting_date}，頁面更新 {page_updated}")
    print(f"共 {len(records)} 匹精選馬，已寫入 {outfile}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
