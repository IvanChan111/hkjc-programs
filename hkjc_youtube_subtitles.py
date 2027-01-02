#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
hkjc_youtube_subtitles.py — 攞 YouTube 影片字幕，整理成乾淨文字

用途：俾一條 YouTube 連結（例如馬會《早着先機》《賽馬預測》《賽後你點睇》），
只下載字幕、唔下載影片，輸出：
  1. 乾淨文字檔 .txt（去時間軸、去重複行，方便閱讀同俾 AI 整理重點）
  2. 時間戳版 .csv（start_sec, timestamp, text，方便按場次時間戳切割）

點行（喺自己電腦行，唔好喺雲端伺服器行——雲端 IP 會俾 YouTube 機械人檢查擋住）：
  1. 第一次用先裝 yt-dlp：  pip install yt-dlp
  2. 攞字幕：              python3 hkjc_youtube_subtitles.py "https://youtu.be/影片編號"
  3. 指定語言（可選）：    python3 hkjc_youtube_subtitles.py "連結" --lang zh-HK
  4. 指定輸出資料夾：      python3 hkjc_youtube_subtitles.py "連結" --outdir ./subtitles

語言優先次序：zh-HK（香港中文）→ yue（粵語）→ zh（中文）→ zh-TW → zh-CN。
官方字幕同自動產生字幕都試；搵唔到就列出可用語言俾你揀。

注意：
- 只供個人閱讀同整理重點，唔好公開、唔好轉載字幕全文（節目版權屬香港賽馬會）。
- 自動產生字幕嘅廣東話同音錯字常見，馬名、人名、數字要對返排位表校正。
- 本程式唔會自動安裝任何嘢；缺 yt-dlp 會講明點裝。
"""

import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile

PREFERRED_LANGS = ["zh-HK", "yue", "zh", "zh-TW", "zh-CN", "zh-Hans", "zh-Hant"]


def check_yt_dlp():
    """確認 yt-dlp 已安裝；冇就講明點裝，唔自動裝。"""
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    # 有啲環境 pip 裝咗但唔喺 PATH，試 python -m yt_dlp
    try:
        subprocess.run(
            [sys.executable, "-m", "yt_dlp", "--version"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )
        return [sys.executable, "-m", "yt_dlp"]
    except Exception:
        print("未裝 yt-dlp。請先喺終端機行一句安裝：")
        print()
        print("    pip install yt-dlp")
        print()
        print("（Windows 如果 pip 唔得，試：python -m pip install yt-dlp）")
        print("裝好之後再行本程式。")
        sys.exit(1)


def list_subtitle_langs(yt_dlp, url):
    """列出影片可用字幕語言（官方 + 自動產生），回傳 (官方集合, 自動集合)。"""
    cmd = yt_dlp + ["--list-subs", "--skip-download", "--no-warnings", url]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    manual, auto = set(), set()
    section = None
    for line in out.splitlines():
        low = line.lower()
        if "available subtitles" in low and "automatic" not in low:
            section = manual
            continue
        if "available automatic captions" in low:
            section = auto
            continue
        if section is not None:
            m = re.match(r"^([A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*)\s+\S", line.strip())
            if m and m.group(1).lower() != "language":
                section.add(m.group(1))
    return manual, auto, out


def pick_lang(manual, auto, requested):
    """揀語言：用戶指定優先，其次官方字幕，再其次自動字幕。"""
    if requested:
        if requested in manual:
            return requested, False
        if requested in auto:
            return requested, True
        return None, None
    for lang in PREFERRED_LANGS:
        if lang in manual:
            return lang, False
    for lang in PREFERRED_LANGS:
        if lang in auto:
            return lang, True
    # 前綴配對，例如 zh-HK 冇但有 zh-HK-xxx 變體
    for pool, is_auto in ((manual, False), (auto, True)):
        for lang in PREFERRED_LANGS:
            for avail in sorted(pool):
                if avail.lower().startswith(lang.lower()):
                    return avail, is_auto
    return None, None


def download_subtitle(yt_dlp, url, lang, is_auto, workdir):
    """只下載字幕（vtt 格式），唔下載影片。回傳 vtt 檔案路徑。"""
    flag = "--write-auto-subs" if is_auto else "--write-subs"
    template = os.path.join(workdir, "%(title).80s.%(ext)s")
    cmd = yt_dlp + [
        flag, "--sub-langs", lang, "--sub-format", "vtt",
        "--skip-download", "--no-warnings",
        "-o", template, url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    vtts = [os.path.join(workdir, f) for f in os.listdir(workdir) if f.endswith(".vtt")]
    if not vtts:
        print("字幕下載失敗。yt-dlp 輸出：")
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
        print()
        print("常見原因：影片冇呢種語言字幕、網絡問題、或者 YouTube 要求登入確認。")
        print("可以試下更新 yt-dlp：pip install -U yt-dlp")
        sys.exit(1)
    return vtts[0]


TS_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[.,](\d{3})"
)
TAG_RE = re.compile(r"<[^>]+>")


def parse_vtt(path):
    """解析 vtt，回傳 [(start_sec, 'HH:MM:SS', text), ...]，已去標籤同重複行。

    自動字幕 vtt 有滾動重複（同一句喺多個 cue 重現、逐字增長），
    用「同上一行相同或者係上一行前綴」規則去重，保留最完整嗰句。
    """
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()

    cues = []
    start_sec = None
    buf = []

    def flush():
        if start_sec is not None and buf:
            text = " ".join(buf).strip()
            text = re.sub(r"\s+", " ", text)
            if text:
                cues.append((start_sec, text))

    for line in lines:
        m = TS_RE.search(line)
        if m:
            flush()
            h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
            start_sec = h * 3600 + mi * 60 + s
            buf = []
            continue
        stripped = line.strip()
        if not stripped:
            flush()
            start_sec = None
            buf = []
            continue
        if stripped.startswith(("WEBVTT", "Kind:", "Language:", "NOTE", "STYLE", "REGION")):
            continue
        if re.fullmatch(r"\d+", stripped):  # cue 編號
            continue
        if start_sec is not None:
            buf.append(TAG_RE.sub("", stripped))
    flush()

    # 去重複：同上一句相同就跳過；上一句係今句前綴（自動字幕逐字增長）
    # 就用今句取代上一句；今句係上一句前綴就跳過。
    cleaned = []
    for sec, text in cues:
        if cleaned:
            prev_sec, prev_text = cleaned[-1]
            if text == prev_text:
                continue
            if text.startswith(prev_text):
                cleaned[-1] = (prev_sec, text)
                continue
            if prev_text.startswith(text):
                continue
        cleaned.append((sec, text))

    return [
        (sec, f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}", text)
        for sec, text in cleaned
    ]


def safe_stem(vtt_path):
    stem = os.path.splitext(os.path.basename(vtt_path))[0]
    stem = re.sub(r"\.[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*$", "", stem)  # 去語言後綴
    stem = re.sub(r"[^\w\- ]+", "", stem, flags=re.UNICODE).strip()
    return stem or "subtitles"


def main():
    ap = argparse.ArgumentParser(
        description="攞 YouTube 字幕，輸出乾淨文字檔同時間戳 CSV（只供個人閱讀）"
    )
    ap.add_argument("url", help="YouTube 影片連結")
    ap.add_argument("--lang", default=None,
                    help="指定字幕語言，例如 zh-HK、yue、en（唔指定就自動揀中文）")
    ap.add_argument("--outdir", default=".",
                    help="輸出資料夾（預設：現時資料夾）")
    args = ap.parse_args()

    yt_dlp = check_yt_dlp()

    print("查緊可用字幕語言……")
    manual, auto, _ = list_subtitle_langs(yt_dlp, args.url)
    lang, is_auto = pick_lang(manual, auto, args.lang)
    if lang is None:
        print("搵唔到合適字幕。")
        if manual:
            print("官方字幕語言：", ", ".join(sorted(manual)))
        if auto:
            print("自動產生字幕語言：", ", ".join(sorted(auto)))
        if not manual and not auto:
            print("呢條片可能冇字幕，或者 YouTube 擋住咗查詢。")
        print("可以用 --lang 指定語言再試，例如：--lang en")
        sys.exit(1)

    kind = "自動產生" if is_auto else "官方"
    print(f"用{kind}字幕：{lang}，下載緊（只下載字幕，唔下載影片）……")

    os.makedirs(args.outdir, exist_ok=True)
    with tempfile.TemporaryDirectory() as workdir:
        vtt_path = download_subtitle(yt_dlp, args.url, lang, is_auto, workdir)
        rows = parse_vtt(vtt_path)
        stem = safe_stem(vtt_path)

    if not rows:
        print("字幕檔係空嘅，解析唔到內容。")
        sys.exit(1)

    txt_path = os.path.join(args.outdir, stem + ".txt")
    csv_path = os.path.join(args.outdir, stem + "_timestamps.csv")

    # 乾淨文字檔：每句一行，方便閱讀同俾 AI 整理
    with open(txt_path, "w", encoding="utf-8") as f:
        for _, _, text in rows:
            f.write(text + "\n")

    # 時間戳版 CSV：utf-8-sig 加 BOM，Excel 開中文唔亂碼
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["start_sec", "timestamp", "text"])
        writer.writerows(rows)

    print(f"完成，共 {len(rows)} 句。")
    print(f"乾淨文字檔：{txt_path}")
    print(f"時間戳 CSV：{csv_path}")
    print()
    print("提醒：只供個人閱讀，唔好公開或轉載字幕全文。")
    if is_auto:
        print("自動字幕廣東話同音錯字常見，馬名人名要對返排位表校正。")


if __name__ == "__main__":
    main()
