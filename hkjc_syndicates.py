#!/usr/bin/env python3
"""抽取馬會註冊團體名單 PDF 入 CSV。

用法：
    python3 hkjc_syndicates.py [輸出目錄] [--pdf 本地PDF路徑]

預設由馬會網站下載 PDF，輸出 hkjc_syndicates_YYYYMMDD.csv
（日期取 PDF 截稿日期，BOM，Excel 開中文唔亂碼）。
欄位：syndicate_zh, syndicate_en, role(manager/member),
      name_zh, name_en, info_date

依賴：poppler 嘅 pdftotext（用 -bbox 座標分欄），
      其餘只用 Python 標準庫。
排版：A4 雙欄，每欄中文左、英文右；中英名按區塊內次序配對，
      英文換行（逗號結尾加短行等）自動歸併。
注意：名單唔包括截稿時未完成註冊嘅經理人/會員（PDF 原註）。
"""
import argparse
import csv
import re
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

URL = ("https://members.hkjc.com/-/media/Sites/JCEW/member/image/"
       "common/list_of_registered_syndicates.pdf")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal research)",
           "Accept-Encoding": "identity"}
COLUMNS = ["syndicate_zh", "syndicate_en", "role",
           "name_zh", "name_en", "info_date"]

# 座標基準（pt，A4 595x842）：左欄中文/英文、右欄中文/英文
# 標題 x≈34/139/303/408，標籤 x≈36/144/305/413，名字 x≈43/150/313/420
ZH_HEADER_X = (40, 310)      # 左/右欄中文標題 x 上限
EN_HEADER_X = (142, 411)     # 英文標題 x 上限（標籤同名字更右）


def fetch_pdf(url, dest):
    # 網站偶爾截斷下載：重試並核對 Content-Length，唔齊就用 curl 後備
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60) as resp, \
                    open(dest, "wb") as fh:
                expected = int(resp.headers.get("Content-Length") or 0)
                got = 0
                while chunk := resp.read(65536):
                    fh.write(chunk)
                    got += len(chunk)
            if not expected or got == expected:
                return
        except Exception:
            if attempt == 2:
                break
    subprocess.run(["curl", "-sL", "-A", HEADERS["User-Agent"],
                    url, "-o", str(dest)], check=True)


def bbox_words(pdf_path):
    """pdftotext -bbox 抽每頁詞語連座標。"""
    with tempfile.NamedTemporaryFile(suffix=".xml", delete=False) as tf:
        xml_path = tf.name
    try:
        subprocess.run(["pdftotext", "-bbox", str(pdf_path), xml_path],
                       check=True, capture_output=True, text=True)
        root = ET.parse(xml_path).getroot()
    except FileNotFoundError:
        sys.exit("搵唔到 pdftotext，請安裝 poppler-utils。")
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    pages = []
    for page in root.findall(".//x:page", ns):
        words = []
        for w in page.findall("x:word", ns):
            words.append({
                "x": float(w.get("xMin")), "y": float(w.get("yMin")),
                "text": w.text or "",
            })
        pages.append(words)
    return pages


def group_lines(words):
    """同 y（容差 2pt）詞語併成一行，按 x 排序。"""
    lines = []
    for w in sorted(words, key=lambda w: (w["y"], w["x"])):
        if lines and abs(w["y"] - lines[-1]["y"]) < 2:
            lines[-1]["words"].append(w)
        else:
            lines.append({"y": w["y"], "words": [w]})
    for ln in lines:
        ln["words"].sort(key=lambda w: w["x"])
        ln["x"] = ln["words"][0]["x"]
        ln["text"] = join_words([w["text"] for w in ln["words"]])
    return lines


def join_words(parts):
    """中文詞唔加空格，英文詞加空格。"""
    out = ""
    for p in parts:
        if out and (out[-1].isascii() and out[-1].isalnum()
                    or p[:1].isascii() and p[:1].isalnum()):
            out += " "
        out += p
    return out.strip()


def merge_wrapped(en_lines, zh_count):
    """英文行多過中文名時，將換行歸併入上一行。"""
    lines = list(en_lines)
    while len(lines) > zh_count and len(lines) > 1:
        cand = None
        for i in range(1, len(lines)):
            prev, cur = lines[i - 1], lines[i]
            if (prev.endswith(",") or len(cur.split()) <= 2
                    or cur.split()[0] in ("Prof", "Dr", "Mr", "Mrs",
                                           "Ms", "Ir", "JP")):
                cand = i
                break
        if cand is None:
            cand = min(range(1, len(lines)),
                       key=lambda i: len(lines[i].split()))
        lines[cand - 1] = lines[cand - 1] + " " + lines[cand]
        del lines[cand]
    return lines


def parse(pages):
    info_date = ""
    for words in pages:
        for w in words:
            if re.fullmatch(r"\d{2}/\d{2}/\d{4}", w["text"]):
                info_date = w["text"]
                break
        if info_date:
            break

    records = []
    stats = {"syndicates": 0, "unpaired_en": 0, "missing_en": 0}
    cur = {"zh": "", "en": ""}   # 當前團體（跨欄/跨頁延續）
    role = None
    zh_names, en_names = [], []

    def flush():
        nonlocal zh_names, en_names
        if not zh_names and not en_names:
            return
        en = merge_wrapped(en_names, len(zh_names))
        if len(en) > len(zh_names):
            stats["unpaired_en"] += len(en) - len(zh_names)
        if len(en) < len(zh_names):
            stats["missing_en"] += len(zh_names) - len(en)
            en += [""] * (len(zh_names) - len(en))
        for i, zh in enumerate(zh_names):
            records.append({
                "syndicate_zh": cur["zh"], "syndicate_en": cur["en"],
                "role": role or "", "name_zh": zh,
                "name_en": en[i] if i < len(en) else "",
                "info_date": info_date,
            })
        for extra in en[len(zh_names):]:
            records.append({
                "syndicate_zh": cur["zh"], "syndicate_en": cur["en"],
                "role": role or "", "name_zh": "", "name_en": extra,
                "info_date": info_date,
            })
        zh_names, en_names = [], []

    for words in pages:
        # 去頁首（y<70）同頁尾註腳（y>760）
        words = [w for w in words if 70 <= w["y"] <= 760]
        for side in (0, 1):  # 左欄先，右欄後
            col = [w for w in words
                   if (w["x"] < 297) == (side == 0)]
            zh_limit = 135 if side == 0 else 405
            zh_lines = group_lines([w for w in col if w["x"] < zh_limit])
            en_lines = group_lines([w for w in col if w["x"] >= zh_limit])

            # 英文行分類：標題 / 標籤 / 名字
            en_header, en_name_lines = [], []
            for ln in en_lines:
                if ln["text"] in ("Managers:", "Members:"):
                    continue
                if ln["x"] < EN_HEADER_X[side]:
                    en_header.append(ln)
                else:
                    en_name_lines.append(ln)

            # 中文行逐行行狀態機；英文名字按 y 落入所屬區塊
            # 先按中文事件切區塊邊界 y
            events = []
            for ln in zh_lines:
                t = ln["text"]
                if t in ("經理人：", "經理人:"):
                    events.append((ln["y"], "manager", ln))
                elif t in ("會員：", "會員:"):
                    events.append((ln["y"], "member", ln))
                elif ln["x"] < ZH_HEADER_X[side]:
                    events.append((ln["y"], "header", ln))
                else:
                    events.append((ln["y"], "name", ln))

            # 英文標題對應中文標題（同欄最近 y）
            header_ys = [y for y, k, _ in events if k == "header"]
            en_header_by_y = {}
            for ln in en_header:
                if header_ys:
                    nearest = min(header_ys, key=lambda y: abs(y - ln["y"]))
                    if abs(nearest - ln["y"]) < 30:
                        en_header_by_y.setdefault(nearest, []).append(
                            ln["text"])

            # 英文名字按 y 分配去事件之間嘅區塊
            bounds = [(y, k) for y, k, _ in events
                      if k in ("header", "manager", "member")]
            en_by_block = {}
            for ln in en_name_lines:
                block = -1
                for i, (by, _) in enumerate(bounds):
                    if ln["y"] > by:
                        block = i
                en_by_block.setdefault(block, []).append(ln["text"])

            block_idx = -1
            last_kind = None
            pending_en = list(en_by_block.get(-1, []))
            if pending_en and role:
                en_names.extend(pending_en)
            for y, kind, ln in events:
                if kind in ("header", "manager", "member"):
                    block_idx += 1
                if kind == "header":
                    en_part = " ".join(en_header_by_y.get(y, []))
                    if last_kind == "header" and role is None:
                        # 團體名換行：併入上一行標題，唔當新團體
                        cur["zh"] = join_words([cur["zh"], ln["text"]])
                        cur["en"] = (cur["en"] + " " + en_part).strip()
                    else:
                        flush()
                        cur = {"zh": ln["text"], "en": en_part}
                        stats["syndicates"] += 1
                        role = None
                elif kind in ("manager", "member"):
                    flush()
                    role = kind
                    en_names = list(en_by_block.get(block_idx, []))
                else:
                    zh_names.append(ln["text"])
                last_kind = kind
            # 欄尾：唔 flush，延續去下一欄/頁；但英文名字已按區塊入好
            # 若欄內冇標籤事件，英文名字屬延續區塊
            if not bounds and en_name_lines and role:
                en_names.extend(ln["text"] for ln in en_name_lines)
    flush()
    return records, info_date, stats


def main():
    ap = argparse.ArgumentParser(description="抽取註冊團體名單入 CSV")
    ap.add_argument("outdir", nargs="?", default=".")
    ap.add_argument("--pdf", help="本地 PDF 路徑（唔下載）")
    ap.add_argument("--url", default=URL)
    args = ap.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    if args.pdf:
        pdf_path = Path(args.pdf)
    else:
        pdf_path = outdir / "list_of_registered_syndicates.pdf"
        fetch_pdf(args.url, pdf_path)

    records, info_date, stats = parse(bbox_words(pdf_path))
    if not records:
        print("抽唔到數據，PDF 排版可能改咗。", file=sys.stderr)
        return 1
    if info_date:
        d, m, y = info_date.split("/")
        stamp = f"{y}{m}{d}"
    else:
        stamp = "unknown"
    outfile = outdir / f"hkjc_syndicates_{stamp}.csv"
    with open(outfile, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(records)
    managers = sum(1 for r in records if r["role"] == "manager")
    members = sum(1 for r in records if r["role"] == "member")
    print(f"截稿日期 {info_date}，團體 {stats['syndicates']} 個")
    print(f"經理人 {managers} 行，會員 {members} 行，共 {len(records)} 行")
    print(f"英文名多出未配對 {stats['unpaired_en']}，"
          f"中文名冇英文對應 {stats['missing_en']}")
    print(f"已寫入 {outfile}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
