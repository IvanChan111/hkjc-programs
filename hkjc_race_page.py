#!/usr/bin/env python3
"""同一場全場馬匹往績＋傷病一頁 HTML。

用法：python3 hkjc_race_page.py 2027/01/01 ST 11 輸出.html
來源：馬會排位表、馬匹往績頁（近三季）、傷患紀錄頁（ovehorse）、
初出馬介紹（new-horse 評語及展望，只涵蓋名單內初出馬）、
本地數據庫 race_reports（上仗競賽事件，今季官方賽事報告）。
只用標準函式庫；逐匹請求加延遲，節制流量。
"""
import html as htmlmod
import json
import os
import sqlite3
import re
import sys
import time
import urllib.request
from datetime import date as _date

H = {'User-Agent': 'Mozilla/5.0'}
BASE = 'https://racing.hkjc.com/zh-hk/local/information/'


def get(url):
    req = urllib.request.Request(url, headers=H)
    return urllib.request.urlopen(req, timeout=30).read().decode('utf-8', 'ignore')


def cells(row):
    return [htmlmod.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', c))).strip()
            for c in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]


def race_runners(date, venue, race):
    page = get(BASE + f'racecard?racedate={date}&Racecourse={venue}&RaceNo={race}')
    out = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        m = re.search(r'horseid=(HK_\d+_[A-Z]\d+)"[^>]*>([^<]+)</a>', row)
        if not m:
            continue
        cs = cells(row)
        if len(cs) == 27:  # 正選
            out.append(dict(no=int(cs[0]), name=m.group(2), hid=m.group(1),
                            brand=cs[4], weight=cs[5], jockey=cs[6], draw=cs[8],
                            trainer=cs[9], rating=cs[11], age=cs[16], gear=cs[22],
                            priority=cs[20], owner=cs[23], sire=cs[24]))
    out.sort(key=lambda r: r['no'])
    return out



def race_runners_db(date, venue, race):
    """排位表過期攞唔到時，用本地數據庫 race_entries 做後備名單。"""
    db = _db_path()
    if not db:
        return []
    iso = _race_date(date).isoformat()
    try:
        con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            'SELECT e.horse_no, e.horse_id, e.draw, e.weight, e.jockey, '
            'e.trainer, e.gear, e.priority, h.brand_no, h.name_zh, h.owner, '
            'h.sire, h.rating_current, h.age FROM race_entries e '
            'LEFT JOIN horses h ON h.horse_id=e.horse_id '
            'WHERE e.race_date=? AND e.venue=? AND e.race_no=? '
            'ORDER BY e.horse_no', (iso, venue, race)).fetchall()
        con.close()
    except sqlite3.Error:
        return []
    return [dict(no=r['horse_no'], name=r['name_zh'] or r['horse_id'],
                 hid=r['horse_id'], brand=r['brand_no'] or '',
                 weight=str(r['weight'] or ''), jockey=r['jockey'] or '',
                 draw=str(r['draw'] or ''), trainer=r['trainer'] or '',
                 rating=str(r['rating_current'] or ''), age=str(r['age'] or ''),
                 gear=r['gear'] or '', priority=r['priority'] or '',
                 owner=r['owner'] or '', sire=r['sire'] or '') for r in rows]


NEW_HORSE_API = 'https://racing.hkjc.com/contentAsset/api/getNewHorse'


def _post_json(url, body):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode('utf-8'),
        headers={**H, 'Content-Type': 'application/json',
                 'Referer': 'https://racing.hkjc.com/zh-hk/local/page/new-horse'})
    return json.loads(urllib.request.urlopen(req, timeout=30).read().decode('utf-8', 'ignore'))


def new_horse_index():
    """初出馬介紹名單：{brandNo: [(racedate_yyyymmdd, path, raceNo), ...]}，新至舊。

    名單只包初出/新馬（每賽日列出嗰批），唔係全部馬都有；
    索引日期範圍有限，太舊初出嘅馬會搵唔到。
    """
    data = _post_json(NEW_HORSE_API, {'lang': 'zh-hk'}).get('data') or []
    idx = {}
    for day in data:
        for c in day.get('children') or []:
            brand = ((c.get('brandNo') or {}).get('value') or '').strip()
            if brand:
                idx.setdefault(brand, []).append(
                    (day.get('name') or '', c.get('path') or '',
                     ((c.get('raceNo') or {}).get('value') or '').strip()))
    return idx


def _html_to_text(h):
    t = re.sub(r'<br\s*/?>', '\n', h or '', flags=re.I)
    t = re.sub(r'</(tr|p|div|table|h\d)>', '\n', t, flags=re.I)
    t = htmlmod.unescape(re.sub(r'<[^>]+>', ' ', t))
    t = re.sub(r'[ \t\xa0]+', ' ', t)
    return re.sub(r'\n\s*\n+', '\n', t).strip()


def new_horse_outlook(r, date, idx):
    """攞初出馬介紹「評語及展望」段；冇就回傳 None，唔作。"""
    rd = date.replace('/', '')
    cands = [c for c in idx.get(r['brand'], []) if c[0] and c[0] <= rd]
    if not cands:
        return None
    racedate, path, race_no = cands[0]  # 賽日或之前最近一次介紹
    time.sleep(0.5)
    resp = _post_json(NEW_HORSE_API,
                      {'lang': 'zh-hk', 'detail': True, 'path': path, 'date': racedate})
    rendered = (((resp.get('data') or {}).get('contents') or {}).get('rendered') or '')
    text = _html_to_text(rendered)
    m = re.search(r'評語及展望[:：]\s*(.*)$', text, re.S)
    if not m or not m.group(1).strip():
        return None
    asof = re.search(r'資料及評語\(截至([^)]+)\)', text)
    paras = [x.strip() for x in m.group(1).split('\n') if x.strip()]
    return dict(racedate=racedate, race_no=race_no,
                asof=asof.group(1) if asof else '', paras=paras)


BT_CACHE = {}


def latest_trial(r, date):
    page = get(BASE + f"trackworkresult?horseid={r['hid']}")
    rd = _race_date(date)
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        cs = cells(row)
        if len(cs) != 5 or cs[1] != '試閘':
            continue
        try:
            d, m, y = (int(x) for x in cs[0].split('/'))
            from datetime import date as _d
            if _d(y, m, d) >= rd:
                continue
        except Exception:
            continue
        detail = cs[3]
        mm = re.search(r'第(\d+)組 \(([^)]+)\) (\d+)M (\S+) [\d. ]*\(([\d.]+)\)', detail)
        t = dict(date=cs[0], venue=cs[2], detail=detail,
                 group=mm.group(1) if mm else '', jockey=mm.group(2) if mm else '',
                 dist=mm.group(3) if mm else '', winner=mm.group(4) if mm else '',
                 win_time=mm.group(5) if mm else '',
                 place='', margin='', positions='', time='', comment='')
        time.sleep(0.5)
        if cs[0] not in BT_CACHE:
            BT_CACHE[cs[0]] = get(BASE + f"btresult?Date={cs[0]}")
        for brow in re.findall(r'<tr[^>]*>(.*?)</tr>', BT_CACHE[cs[0]], re.S):
            if r['name'] in brow:
                bcs = cells(brow)
                if len(bcs) >= 10 and r['name'] in bcs[0]:
                    t['place'] = bcs[3].lstrip('0') or bcs[3]
                    t['margin'] = bcs[5]
                    t['positions'] = bcs[6]
                    t['time'] = bcs[7]
                    t['comment'] = bcs[9]
                    break
        return t
    return None


def horse_detail(r, date):
    page = get(BASE + f"horse?horseid={r['hid']}")
    info = {}
    starts = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        cs = cells(row)
        if len(cs) == 3 and cs[1] == ':':
            info[cs[0]] = cs[2]
        if len(cs) >= 18 and re.fullmatch(r'\d{2}/\d{2}/\d{2}', cs[2] or ''):
            starts.append(cs[:18])
    r['info'] = info
    r['starts'] = starts  # 馬會頁由近至舊
    time.sleep(0.5)
    vet = get(BASE + f"ovehorse?horseid={r['hid']}")
    records = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', vet, re.S):
        cs = cells(row)
        if len(cs) == 3 and re.fullmatch(r'\d{2}/\d{2}/\d{4}', cs[0] or ''):
            records.append(cs)
    r['vet'] = records
    time.sleep(0.5)
    r['trial'] = latest_trial(r, date)
    return r



def _parse_int(v):
    m = re.search(r'-?\d+', str(v or ''))
    return int(m.group()) if m else None


def _race_date(date):
    y, m, d = (int(x) for x in date.split('/'))
    return _date(y, m, d)


def _start_date(v):
    try:
        d, m, y = (int(x) for x in str(v).split('/'))
        return _date(2000 + y, m, d)
    except Exception:
        return None


def season_label(v):
    """馬季由8月1日至翌年7月31日，按賽事日期（dd/mm/yy）判斷。

    例：06/12/26 -> 26/27 馬季；21/06/26 -> 25/26 馬季。
    """
    d = _start_date(v)
    if d is None:
        return None
    start_year = d.year if d.month >= 8 else d.year - 1
    return f'{start_year % 100:02d}/{(start_year + 1) % 100:02d} 馬季'


def eligible_starts(r, date):
    """只用賽日之前往績，避免賽後重跑時將當日賽果計入水位。"""
    rd = _race_date(date)
    return [cs for cs in r['starts']
            if (_start_date(cs[2]) is not None and _start_date(cs[2]) < rd)]


def _lbw_lengths(v, place):
    if place == 1:
        return 0.0
    t = str(v or '').strip()
    if not t or t == '--':
        return None
    small = {'鼻位': 0.05, '短馬頭位': 0.1, '頭位': 0.2, '頸位': 0.3}
    for k, val in small.items():
        if k in t:
            return val
    if '多個馬位' in t:
        return 99.0
    m = re.fullmatch(r'(?:(\d+)-)?(\d+)/(\d+)', t)
    if m:
        return int(m.group(1) or 0) + int(m.group(2)) / int(m.group(3))
    try:
        return float(t)
    except ValueError:
        return None


def waterline_info(r, date):
    """計今日評分對上次贏馬／入位評分水位。

    回傳 (badges, source_rows)：badges 每項係 dict(text, cls)；
    source_rows 係 {往績行index: 'win'|'place'}，用嚟標示水位來源。
    """
    starts = eligible_starts(r, date)
    current = _parse_int(r['rating'])
    parsed = [(_parse_int(cs[1]), _parse_int(cs[8])) for cs in starts]
    win_idx = next((i for i, (pl, rt) in enumerate(parsed)
                    if pl == 1 and rt is not None), None)
    place_idx = next((i for i, (pl, rt) in enumerate(parsed)
                      if pl is not None and pl <= 3 and rt is not None), None)
    sources = {}
    if place_idx is not None:
        sources[place_idx] = 'place'
    if win_idx is not None:
        sources[win_idx] = 'win'  # 同一仗係贏馬就用贏馬色
    badges = []
    if current is None:
        return badges, sources
    # 上仗接近：頭五名，或者輸少於五個馬位
    last_close = False
    if starts:
        pl = parsed[0][0]
        lbw = _lbw_lengths(starts[0][11], pl)
        last_close = bool((pl is not None and pl <= 5) or
                          (lbw is not None and lbw < 5))
    for kind, idx, label in (('win', win_idx, '贏馬'), ('place', place_idx, '入位')):
        if idx is None:
            continue
        if kind == 'place' and idx == win_idx:
            continue  # 上次入位就係上次贏馬，唔重複出徽章
        water = parsed[idx][1]
        diff = water - current
        if diff < 0:
            continue  # 高過水位唔顯示徽章
        # 剛跌穿：水位嗰仗之後、今日之前，冇一仗評分低過或等於水位
        just = all(rt is None or rt > water for _, rt in parsed[:idx])
        tags = []
        if just:
            tags.append('剛跌穿' if diff > 0 else '剛跌至水位')
        if last_close:
            tags.append('上仗接近')
        tag_txt = ('｜' + '、'.join(tags)) if tags else ''
        if diff > 0:
            text = f'低過{label}水位{diff}分（{water}→{current}）{tag_txt}'
            cls = 'badge-win' if kind == 'win' else 'badge-place'
        else:
            text = f'等於{label}水位（{water}分）{tag_txt}'
            cls = 'badge-equal'
        badges.append(dict(text=text, cls=cls))
    return badges, sources


GEAR_NAMES = {'B': '眼罩', 'BO': '單邊眼罩', 'BL': '左邊防斜跑刺墊',
              'BR': '右邊防斜跑刺墊', 'BK': '閘氈', 'CC': '喉托',
              'CO': '單邊羊毛面箍', 'CP': '羊毛面箍', 'E': '耳塞',
              'H': '頭罩', 'P': '防沙眼罩', 'PC': '半掩防沙眼罩',
              'PS': '單邊半掩防沙眼罩', 'SB': '羊毛額箍', 'SR': '鼻箍',
              'TT': '綁繫舌帶', 'V': '開縫眼罩', 'VO': '單邊開縫眼罩',
              'XB': '交叉鼻箍'}


def gear_changes(gear):
    """排位表配備代號：1首次、2重戴、-除去。回傳變動文字清單。"""
    out = []
    for tok in str(gear or '').split('/'):
        m = re.fullmatch(r'([A-Z]+)(1|2|-)?', tok.strip())
        if not m or not m.group(2):
            continue
        name = GEAR_NAMES.get(m.group(1), m.group(1))
        act = {'1': '首次', '2': '重戴', '-': '除去'}[m.group(2)]
        out.append(f'{act}{name}')
    return out


def priority_label(priority):
    """優先參賽次序：+王牌、*獲得優先出賽、數字練馬師次序。"""
    p = str(priority or '').strip()
    labels = []
    if '+' in p:
        labels.append('王牌')
    if '*' in p:
        labels.append('優先出賽')
    num = re.search(r'\d+', p)
    if num:
        labels.append(f'練馬師優先次序{num.group()}')
    return '、'.join(labels)


def signal_badges(r):
    """王牌/優先出賽權/練馬師次序/配備變動徽章，同評分水位徽章同一區顯示。
    王牌金底、優先出賽權藍底、練馬師次序2或以上灰底（次序1唔顯示，
    因為係正常首選；次序2代表同廄有馬排佢前面，部署次選要睇得出）、
    配備變動紫底。冇呢啲訊號就回傳空清單，唔出徽章。"""
    out = []
    p = str(r.get('priority') or '')
    if '+' in p:
        out.append(dict(text='王牌', cls='badge-ace'))
    elif '*' in p:
        out.append(dict(text='優先出賽權', cls='badge-priority'))
    else:
        num = re.search(r'\d+', p)
        if num and int(num.group()) >= 2:
            out.append(dict(text=f'練馬師次序{num.group()}', cls='badge-order'))
    for change in gear_changes(r.get('gear')):
        out.append(dict(text=f'配備變動：{change}', cls='badge-gear'))
    return out


def _db_path():
    """搵本地數據庫：環境變數 HKJC_DB、程式旁、上一層、預設工作區。"""
    cands = [os.environ.get('HKJC_DB'),
             os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'hkjc.db'),
             os.path.expanduser('~/workspace/horse-racing/hkjc.db'),
             os.path.join(os.path.dirname(os.path.abspath(__file__)), 'hkjc.db')]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def last_race_report(r, date):
    """上仗競賽事件：以賽日前最近一仗日期為準，按烙號查 race_reports。

    唔直接攞數據庫最新一筆，避免上仗係上季/海外而誤配今季舊仗。
    回傳 dict 或 None；r['last_start'] 記錄上仗基本資料俾顯示用。
    """
    starts = eligible_starts(r, date)
    if not starts:
        r['last_start'] = None
        return None
    cs = starts[0]
    d = _start_date(cs[2])
    r['last_start'] = dict(date=d.isoformat() if d else cs[2], race_no=cs[0],
                           place=cs[1], venue_course=cs[3], distance=cs[4],
                           race_class=cs[6], draw=cs[7], jockey=cs[10])
    if d is None:
        return None
    db = _db_path()
    if not db:
        return None
    try:
        con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        row = con.execute(
            'SELECT race_date, venue, race_no, place, draw, jockey, '
            'incident_text, tags FROM race_reports '
            'WHERE brand_no=? AND race_date=? ORDER BY race_no LIMIT 1',
            (r['brand'], d.isoformat())).fetchone()
        con.close()
    except sqlite3.Error:
        return None
    return dict(row) if row else None


PP_HEAD = ['場次', '名次', '日期', '馬場/跑道', '途程', '場地', '班次', '檔位',
           '評分', '練馬師', '騎師', '頭馬距離', '賠率', '負磅', '走位',
           '時間', '排位體重', '配備']

CSS = """
body{font-family:-apple-system,'PingFang HK','Microsoft JhengHei',sans-serif;
 margin:0;padding:12px;background:#f4f6f4;color:#1c2b1e;font-size:14px}
h1{font-size:20px} h2{font-size:17px;margin:0 0 4px}
section{background:#fff;border-radius:10px;padding:12px;margin:14px 0;
 box-shadow:0 1px 4px rgba(0,0,0,.08)}
.meta{color:#445;margin-bottom:8px;line-height:1.6}
.wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;white-space:nowrap;font-size:12.5px}
th,td{border:1px solid #dde3dd;padding:4px 6px;text-align:center}
th{background:#1e5c38;color:#fff}
td.l{text-align:left;white-space:normal;min-width:220px}
.win{font-weight:700;color:#b3001b}
.badge{display:inline-block;padding:3px 10px;border-radius:12px;font-weight:700;
 margin:2px 4px 2px 0;color:#fff}
.badge-win{background:#c0392b}
.badge-place{background:#e67e22}
.badge-equal{background:#f1c40f;color:#5b4a00}
.badge-ace{background:#d4a017;color:#3d2c00}
.badge-priority{background:#2471a3}
.badge-gear{background:#7d3c98}
.badge-order{background:#7f8c8d}
.badge-incident{background:#117a65}
.incident{line-height:1.75;background:#f2f8f6;border:1px solid #bfe0d6;
 border-radius:8px;padding:8px 12px;margin:8px 0}
.water-note{font-size:12px;color:#778;margin:2px 0 8px}
tr.season-bar td{background:#0e3a22;color:#fff;font-weight:700;
 text-align:left;padding:5px 8px;letter-spacing:.05em}
tr.water-win td{background:#ffe1e1}
tr.water-place td{background:#ffedd5}
.none{color:#778}
.outlook{line-height:1.75;background:#fbfaf3;border:1px solid #e8e2c8;
 border-radius:8px;padding:8px 12px;margin:8px 0}
.outlook p{margin:6px 0}
nav a{display:inline-block;margin:2px;padding:4px 8px;background:#e3eee5;
 border-radius:12px;color:#1e5c38;text-decoration:none}
"""


def esc(s):
    return htmlmod.escape(str(s))


def render(date, venue, race, runners):
    venue_zh = {'ST': '沙田', 'HV': '跑馬地'}.get(venue, venue)
    parts = [f'<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">'
             f'<meta name="viewport" content="width=device-width,initial-scale=1">'
             f'<title>{date} {venue_zh}第{race}場 往績＋傷病</title>'
             f'<style>{CSS}</style></head><body>',
             f'<h1>{date} {venue_zh}第{race}場 — 全場往績＋傷病</h1>',
             '<p>往績為馬會近三季紀錄，由近至舊；傷病為馬會傷患紀錄頁。'
             '資料整理作觀察用途。評分水位徽章：紅＝低過上次贏馬評分，'
             '橙＝低過上次入位（頭三）評分，黃＝等於水位；往績表底色行係水位來源。'
             '金＝王牌，藍＝優先出賽權，灰＝練馬師次序2或以上（同廄次選），'
             '紫＝配備變動，青＝上仗競賽事件標籤。'
             '已排除賽日當日及之後往績。</p><nav>']
    for r in runners:
        parts.append(f'<a href="#h{r["no"]}">{r["no"]} {esc(r["name"])}</a>')
    parts.append('</nav>')
    for r in runners:
        info = r['info']
        parts.append(f'<section id="h{r["no"]}">')
        parts.append(f'<h2>{r["no"]}號 {esc(r["name"])}（{esc(r["brand"])}）</h2>')
        badges, sources = waterline_info(r, date)
        all_badges = badges + signal_badges(r)
        if all_badges:
            parts.append('<div>' + ''.join(
                f'<span class="badge {b["cls"]}">{esc(b["text"])}</span>'
                for b in all_badges) + '</div>')
        if badges:
            parts.append('<div class="water-note">水位只係提醒，唔等於保證；'
                         '跌太多可能係狀態下滑。剛跌穿＋上仗接近先最值得留意。</div>')
        starts = eligible_starts(r, date)
        parts.append(
            '<div class="meta">'
            f'騎師 {esc(r["jockey"])}｜練馬師 {esc(r["trainer"])}｜'
            f'檔位 {esc(r["draw"])}｜負磅 {esc(r["weight"])}磅｜'
            f'評分 {esc(r["rating"])}｜配備 {esc(r["gear"] or "--")}'
            f'{"（變動：" + esc("、".join(gear_changes(r["gear"]))) + "）" if gear_changes(r["gear"]) else ""}'
            f'｜優先參賽 {esc(priority_label(r.get("priority")) or "--")}'
            f'（排位表 {esc(r.get("priority") or "--")}）<br>'
            f'出生地/馬齡 {esc(info.get("出生地 / 馬齡", "--"))}｜'
            f'毛色/性別 {esc(info.get("毛色 / 性別", "--"))}｜'
            f'進口 {esc(info.get("進口類別", "--"))}｜'
            f'冠-亞-季-出賽 {esc(info.get("冠-亞-季-總出賽次數*", "--"))}<br>'
            f'馬主 {esc(info.get("馬主", r["owner"]))}｜'
            f'父系 {esc(info.get("父系", r["sire"]))}｜'
            f'母系 {esc(info.get("母系", "--"))}｜'
            f'外祖父 {esc(info.get("外祖父", "--"))}</div>')
        t = r.get('trial')
        if t:
            place_txt = f"第{t['place']}名" if t['place'] else '名次未有'
            margin_txt = f"（負{t['margin']}）" if t['margin'] else ''
            comment_txt = t['comment'] or '冇評語'
            parts.append(
                '<div class="meta"><b>最近試閘</b> '
                f"{esc(t['date'])} {esc(t['venue'])} {esc(t['dist'])}米 "
                f"第{esc(t['group'])}組｜騎師 {esc(t['jockey'])}｜"
                f"{place_txt}{margin_txt}｜走位 {esc(t['positions'] or '--')}｜"
                f"時間 {esc(t['time'] or '--')}（頭馬 {esc(t['winner'])} {esc(t['win_time'])}）<br>"
                f"評語：{esc(comment_txt)}</div>")
        else:
            parts.append('<div class="meta"><b>最近試閘</b> 冇試閘紀錄。</div>')
        parts.append('<h3>上仗賽事資料（競賽事件）</h3>')
        rep = r.get('last_report')
        ls = r.get('last_start')
        if ls:
            parts.append(
                '<div class="water-note">上仗 '
                f"{esc(ls['date'])} {esc(ls['venue_course'])} {esc(ls['distance'])}米 "
                f"{esc(ls['race_class'])}班 賽事編號{esc(ls['race_no'])}｜"
                f"名次 {esc(ls['place'])}｜檔位 {esc(ls['draw'])}｜騎師 {esc(ls['jockey'])}</div>")
        if rep:
            tags = [x for x in re.split(r'[、,，]', rep.get('tags') or '') if x.strip()]
            if tags:
                parts.append('<div>' + ''.join(
                    f'<span class="badge badge-incident">上仗：{esc(x.strip())}</span>'
                    for x in tags) + '</div>')
            txt = (rep.get('incident_text') or '').strip()
            if txt:
                parts.append(f'<div class="incident">{esc(txt)}</div>')
            else:
                parts.append('<p class="none">上仗賽事報告冇競賽事件紀錄。</p>')
            parts.append('<div class="water-note">來源：馬會官方賽事報告（本地數據庫 race_reports），原文節錄。</div>')
        elif ls:
            parts.append('<p class="none">數據庫冇上仗競賽事件紀錄'
                         '（賽事報告只涵蓋今季，或上仗唔係本地賽事）。</p>')
        else:
            parts.append('<p class="none">冇上仗紀錄（可能初出）。</p>')
        parts.append('<h3>評語及展望（初出馬介紹）</h3>')
        o = r.get('outlook')
        if o:
            rd = o['racedate']
            rd_txt = f"{rd[:4]}-{rd[4:6]}-{rd[6:]}" if len(rd) == 8 else rd
            asof_txt = f"｜資料及評語截至{esc(o['asof'])}" if o['asof'] else ''
            parts.append(f'<div class="water-note">初出介紹賽日 {esc(rd_txt)}'
                         f" 第{esc(o['race_no'])}場{asof_txt}；"
                         '特約供應商製作，非馬會官方資訊。</div>')
            parts.append('<div class="outlook">' + ''.join(
                f'<p>{esc(x)}</p>' for x in o['paras']) + '</div>')
        else:
            parts.append('<p class="none">冇初出馬介紹評語及展望'
                         '（名單只涵蓋初出/新馬，索引範圍外或非初出馬冇呢節）。</p>')
        parts.append('<h3>往績（近三季）</h3>')
        if starts:
            parts.append('<div class="wrap"><table><tr>' +
                         ''.join(f'<th>{h}</th>' for h in PP_HEAD) + '</tr>')
            prev_season = None
            for i, cs in enumerate(starts):
                season = season_label(cs[2])
                if season is not None and season != prev_season:
                    parts.append(
                        f'<tr class="season-bar">'
                        f'<td colspan="{len(PP_HEAD)}">{esc(season)}</td></tr>')
                    prev_season = season
                tds = []
                for j, v in enumerate(cs):
                    cls = ' class="win"' if j == 1 and v.lstrip('0') == '1' else ''
                    tds.append(f'<td{cls}>{esc(v)}</td>')
                tr_cls = f' class="water-{sources[i]}"' if i in sources else ''
                parts.append(f'<tr{tr_cls}>' + ''.join(tds) + '</tr>')
            parts.append('</table></div>')
        else:
            parts.append('<p class="none">近三季冇往績紀錄（可能初出）。</p>')
        parts.append('<h3>傷患紀錄</h3>')
        if r['vet']:
            parts.append('<div class="wrap"><table>'
                         '<tr><th>日期</th><th>詳情</th><th>通過日期</th></tr>')
            for d, detail, passed in r['vet']:
                parts.append(f'<tr><td>{esc(d)}</td><td class="l">{esc(detail)}</td>'
                             f'<td>{esc(passed)}</td></tr>')
            parts.append('</table></div>')
        else:
            parts.append('<p class="none">冇傷患紀錄。</p>')
        parts.append('</section>')
    parts.append('</body></html>')
    return '\n'.join(parts)


def main():
    date, venue, race, outfile = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    runners = race_runners(date, venue, race) or race_runners_db(date, venue, race)
    nh_idx = new_horse_index()
    print(f'正選 {len(runners)} 匹')
    for r in runners:
        horse_detail(r, date)
        r['outlook'] = new_horse_outlook(r, date, nh_idx)
        r['last_report'] = last_race_report(r, date)
        badges, _ = waterline_info(r, date)
        print(r['no'], r['name'], '往績', len(eligible_starts(r, date)),
              '傷病', len(r['vet']),
              '徽章', '；'.join(b['text'] for b in badges) or '冇',
              '試閘', (r['trial']['date'] + ' 第' + r['trial']['place'] + '名 ' + (r['trial']['comment'] or '冇評語')) if r.get('trial') else '冇',
              '展望', (r['outlook']['racedate'] + ' ' + str(len(r['outlook']['paras'])) + '段') if r.get('outlook') else '冇',
              '配備變動', '、'.join(gear_changes(r['gear'])) or '冇',
              '優先', priority_label(r.get('priority')) or '冇',
              '上仗事件', (r['last_report']['tags'] or '冇標籤') if r.get('last_report') else '冇紀錄')
        time.sleep(0.5)
    with open(outfile, 'w', encoding='utf-8') as f:
        f.write(render(date, venue, race, runners))
    print('已輸出', outfile)


if __name__ == '__main__':
    main()
