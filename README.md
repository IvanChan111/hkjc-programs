# HKJC 程式集

Ivan 賽馬數據程式，布甸協助撰寫。全部只用 Python 標準庫，唔使安裝套件。

## 程式

- `hkjc_last_run_reminder.py` — 爬馬會「上仗備忘」表格入 CSV
  - 運行：`python3 hkjc_last_run_reminder.py [輸出目錄]`
  - 輸出：`hkjc_last_run_reminder_YYYYMMDD.csv`（日期取賽日，BOM，Excel 唔亂碼）
  - 頁面只節錄精選馬，備忘係數據供應商分析員撰寫，唔係官方資訊
  - 舊數據檔 last-run-reminder-data-chi.txt 已停更，唔好用
- `hkjc_page_download.py` — 下載成個網頁原始 HTML 加純文字版
  - 運行：`python3 hkjc_page_download.py <網址> [輸出目錄]`
  - JS 動態頁純文字可能抽唔齊，原始 HTML 通常有齊 payload

## 注意

觀察研究用途。未滿 18 歲不得投注。爬蟲請節制頻率，唔好加重網站負荷。
- `hkjc_windtracker.py` — 爬風向追蹤 API 入 CSV（沙田+跑馬地各4測風點+氣象站）
  - 運行：`python3 hkjc_windtracker.py [輸出目錄] [--watch 60]`
  - 輸出：`hkjc_windtracker_YYYYMMDD.csv`，append 自動去重
  - API 有查詢白名單，內嵌查詢唔好改欄位
- `hkjc_draw_stats.py` — 檔位統計爬蟲入 CSV（408組合，Year係累計唔好相加）
- `singtao_racing_collect.py` — 星島晨操動態+馬圈快訊收集（--full全文版只供個人閱讀，唔好上載公開repo）
- `hkjc_syndicates.py` — 馬會註冊團體名單PDF抽取入CSV（需poppler pdftotext）
- `hkjc_race_page.py` — 同一場全場馬匹往績+傷患+最近試閘一頁HTML，連評分水位徽章同馬季分隔bar
- `hkjc_db_import.py` — SQLite數據庫匯入，逐個馬房入庫（往績/傷病/試閘/團體），數據庫檔唔入repo
