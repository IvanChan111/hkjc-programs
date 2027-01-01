#!/usr/bin/env python3
"""爬 HKJC 風向追蹤（windtracker）數據入 CSV。

用法：
    python3 hkjc_windtracker.py [輸出目錄]
    python3 hkjc_windtracker.py [輸出目錄] --watch 60

--watch 秒數：定時重複爬（例如 60 秒一次），Ctrl+C 停。
輸出：hkjc_windtracker_YYYYMMDD.csv，append 模式，
同一馬場+測風點+更新時間唔重複寫。BOM，Excel 唔亂碼。
只用 Python 標準庫。

原理：頁面經 GraphQL endpoint 攞數據：
    POST https://info.cld.hkjc.com/graphql/base/
endpoint 有 query 白名單，query 文字要同頁面原版一字不差，
改欄位會回 WHITELIST_ERROR。沙田 ST、跑馬地 HV 各 4 個
sectional 測風點（A-D）加 1 個 weatherStation（E，連溫濕度等）。
"""
import argparse
import csv
import gzip
import json
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

ENDPOINT = "https://info.cld.hkjc.com/graphql/base/"
REFERER = "https://racing.hkjc.com/zh-hk/local/info/windtracker"

# 白名單 query，唔好改
QUERY = """query Weather {
  weather {
    racecourse
    sectional {
      location
      date
      time
      avgCorrectedWindDirection
      avgCorrectedWindSpeed
      correctedGustDirection
      correctedGustSpeed
      gpsPosition
      supplyVoltage
      status
      isValid
    }
    weatherStation {
      location
      date
      time
      avgCorrectedWindDirection
      avgCorrectedWindSpeed
      correctedGustDirection
      correctedGustSpeed
      gpsPosition
      supplyVoltage
      relativeHumidity
      temperature
      solarRadiation
      sunshineHour
      pressure
      correctedGustSpeedDailyMax
      relativeHumidityDailyMax
      relativeHumidityDailyMin
      temperatureDailyMax
      temperatureDailyMin
      rainFallPrecipitation1Min
      rainFallPrecipitation10Min
      rainPrecipitationDailyTotal
      soilVolumeticWaterContent
      soilMoistureLoss1Min
      soilMoistureLossDailyTotal
      soilMoistureLoss24H
      status
      isValid
    }
  }
}"""

COLUMNS = [
    "racecourse", "point_type", "location", "date", "time",
    "wind_direction", "wind_speed_kmh",
    "gust_direction", "gust_speed_kmh",
    "temperature_c", "relative_humidity_pct", "pressure_hpa",
    "rain_1min_mm", "rain_10min_mm", "rain_daily_mm",
    "status", "is_valid",
]


def fetch_weather():
    body = json.dumps({"variables": None, "query": QUERY}).encode()
    req = urllib.request.Request(ENDPOINT, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (compatible; personal research)",
        "Referer": REFERER,
        "Origin": "https://racing.hkjc.com",
        "Accept-Encoding": "gzip",
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    data = json.loads(raw.decode("utf-8"))
    if data.get("errors"):
        raise RuntimeError(f"GraphQL 錯誤：{data['errors']}")
    return data["data"]["weather"]


def to_records(weather):
    records = []
    for course in weather:
        points = [("sectional", p) for p in course.get("sectional") or []]
        if course.get("weatherStation"):
            points.append(("weatherStation", course["weatherStation"]))
        for ptype, p in points:
            records.append({
                "racecourse": course.get("racecourse", ""),
                "point_type": ptype,
                "location": p.get("location", ""),
                "date": p.get("date", ""),
                "time": p.get("time", ""),
                "wind_direction": p.get("avgCorrectedWindDirection", ""),
                "wind_speed_kmh": p.get("avgCorrectedWindSpeed", ""),
                "gust_direction": p.get("correctedGustDirection", ""),
                "gust_speed_kmh": p.get("correctedGustSpeed", ""),
                "temperature_c": p.get("temperature", ""),
                "relative_humidity_pct": p.get("relativeHumidity", ""),
                "pressure_hpa": p.get("pressure", ""),
                "rain_1min_mm": p.get("rainFallPrecipitation1Min", ""),
                "rain_10min_mm": p.get("rainFallPrecipitation10Min", ""),
                "rain_daily_mm": p.get("rainPrecipitationDailyTotal", ""),
                "status": p.get("status", ""),
                "is_valid": p.get("isValid", ""),
            })
    return records


def append_csv(records, outdir):
    stamp = date.today().strftime("%Y%m%d")
    outfile = outdir / f"hkjc_windtracker_{stamp}.csv"
    existing = set()
    if outfile.exists():
        with open(outfile, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                existing.add((row["racecourse"], row["location"],
                              row["date"], row["time"]))
    new = [r for r in records
           if (r["racecourse"], r["location"], r["date"], r["time"])
           not in existing]
    write_header = not outfile.exists()
    with open(outfile, "a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if write_header:
            writer.writeheader()
        writer.writerows(new)
    return outfile, len(new)


def run_once(outdir):
    records = to_records(fetch_weather())
    outfile, added = append_csv(records, outdir)
    latest = max((r["date"] + " " + r["time"] for r in records), default="")
    print(f"最新數據 {latest}，共 {len(records)} 個測風點，"
          f"新增 {added} 行入 {outfile}")
    return records


def main():
    ap = argparse.ArgumentParser(description="HKJC windtracker 爬蟲")
    ap.add_argument("outdir", nargs="?", default=".", help="輸出目錄")
    ap.add_argument("--watch", type=int, default=0,
                    help="定時重複爬秒數，0=只爬一次")
    args = ap.parse_args()
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        if args.watch > 0:
            while True:
                try:
                    run_once(outdir)
                except Exception as e:
                    print(f"失敗：{e}", file=sys.stderr)
                time.sleep(args.watch)
        else:
            run_once(outdir)
    except KeyboardInterrupt:
        print("已停。")
    except Exception as e:
        print(f"失敗：{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
