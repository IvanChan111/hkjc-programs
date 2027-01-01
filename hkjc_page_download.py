#!/usr/bin/env python3
"""下載成個網頁原始 HTML，同抽出純文字版。

用法：
    python3 hkjc_page_download.py <網址> [輸出目錄]

例：
    python3 hkjc_page_download.py https://racing.hkjc.com/zh-hk/local/page/last-run-reminder

輸出兩個檔案（檔名由網址最後一段加日期組成）：
    <名>_YYYYMMDD.html   原始網頁，瀏覽器開到
    <名>_YYYYMMDD.txt    抽出嘅純文字
只用 Python 標準庫。

注意：JS 動態載入嘅內容可能唔喺原始 HTML 入面；
馬會新版頁面數據多數嵌喺 HTML payload，原始檔通常齊。
"""
import re
import sys
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal research)"}


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if tag in ("p", "div", "tr", "li", "h1", "h2", "h3", "br"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    url = sys.argv[1]
    outdir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(".")
    outdir.mkdir(parents=True, exist_ok=True)

    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
    html = raw.decode(charset, errors="replace")

    name = Path(urlparse(url).path).name or "page"
    name = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    stamp = date.today().strftime("%Y%m%d")
    html_file = outdir / f"{name}_{stamp}.html"
    txt_file = outdir / f"{name}_{stamp}.txt"
    html_file.write_text(html, encoding="utf-8")

    parser = TextExtractor()
    parser.feed(html)
    text = "\n".join(p for p in parser.parts if p.strip())
    text = re.sub(r"\n{3,}", "\n\n", text)
    txt_file.write_text(text, encoding="utf-8-sig")

    print(f"原始網頁：{html_file}（{len(raw)} bytes）")
    print(f"純文字版：{txt_file}（{len(text)} 字）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
