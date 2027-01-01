#!/usr/bin/env python3
"""爬 HKJC 檔位統計（進階搜尋）入 CSV。

用法：
    python3 hkjc_draw_stats.py [輸出目錄] [--season 2026] [--delay 0.5]

預設爬晒三季（24/25、25/26、26/27）全部馬場/賽道/途程組合，
場地狀況用「全部」。輸出 hkjc_draw_stats_YYYYMMDD.csv（BOM）。
只用 Python 標準庫。請求之間有延遲，唔好加重網站負荷。

注意：進階搜尋係逐季統計；主頁顯示嘅係三季合計。
樣本細嘅組合（出賽次數少）比率波動大，引用要講樣本數。
"""
import argparse
import csv
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://racing.hkjc.com/zh-hk/local/information/drawadvsearch"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal research)"}

# 馬場 -> (賽道列表, 途程列表, 場地狀況全部代碼)
VENUES = {
    "STT": (["A", "A+2", "A+3", "B", "B+2", "C", "C+3"],
            [1000, 1200, 1400, 1600, 1800, 2000, 2200, 2400]),
    "STA": ([""], [1200, 1650, 1800]),
    "HVT": (["A", "A+2", "B", "B+2", "B+3", "C", "C+3"],
            [1000, 1200, 1650, 1800, 2200]),
    "CHT": (["A", "A+2", "A+3", "B", "B+2", "C", "C+3"],
            [1200, 1400, 1600, 1800, 2000, 2200]),
}
SEASONS = ["2024", "2025", "2026"]

COLUMNS = ["season", "racecourse", "course", "distance_m", "going",
           "draw", "starts", "wins", "seconds", "thirds", "fourths",
           "win_pct", "quinella_pct", "place_pct", "top4_pct"]


class RowParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None


def fetch(season, venue, course, distance):
    params = {"Year": season, "Racecourse": venue,
              "Distance": distance, "Going": "ALL"}
    if course:
        params["Course"] = course
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse(html, season, venue, course, distance):
    parser = RowParser()
    parser.feed(html)
    records = []
    for row in parser.rows:
        # 數據行：檔位 出賽 冠 亞 季 殿 勝出率 入Q率 上名率 前4率
        if len(row) < 10 or not row[0].isdigit():
            continue
        records.append({
            "season": season, "racecourse": venue, "course": course,
            "distance_m": distance, "going": "ALL",
            "draw": row[0], "starts": row[1], "wins": row[2],
            "seconds": row[3], "thirds": row[4], "fourths": row[5],
            "win_pct": row[6], "quinella_pct": row[7],
            "place_pct": row[8], "top4_pct": row[9],
        })
    return records


def main():
    ap = argparse.ArgumentParser(description="爬 HKJC 檔位統計入 CSV")
    ap.add_argument("outdir", nargs="?", default=".")
    ap.add_argument("--season", choices=SEASONS, help="只爬指定馬季")
    ap.add_argument("--delay", type=float, default=0.5,
                    help="請求間延遲秒數（預設0.5）")
    args = ap.parse_args()

    seasons = [args.season] if args.season else SEASONS
    combos = [(s, v, c, d) for s in seasons
              for v, (courses, dists) in VENUES.items()
              for c in courses for d in dists]
    print(f"共 {len(combos)} 個組合，開始爬…")

    records, empty, failed = [], 0, 0
    for i, (s, v, c, d) in enumerate(combos, 1):
        try:
            rows = parse(fetch(s, v, c, d), s, v, c, d)
            # 只保留有出賽嘅檔位行
            rows = [r for r in rows if r["starts"].isdigit()
                    and int(r["starts"]) > 0]
            if rows:
                records.extend(rows)
            else:
                empty += 1
        except Exception as e:
            failed += 1
            print(f"失敗 {s} {v} {c} {d}: {e}", file=sys.stderr)
        if i % 50 == 0:
            print(f"已爬 {i}/{len(combos)}，累積 {len(records)} 行")
        time.sleep(args.delay)

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    outfile = outdir / f"hkjc_draw_stats_{date.today():%Y%m%d}.csv"
    with open(outfile, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(records)
    print(f"完成：{len(records)} 行數據，{empty} 個組合冇賽事，"
          f"{failed} 個失敗，已寫入 {outfile}")
    return 0 if records else 1


if __name__ == "__main__":
    raise SystemExit(main())
