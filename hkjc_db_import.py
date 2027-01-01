#!/usr/bin/env python3
"""SQLite 數據庫匯入：逐個馬房入庫，可重跑增量（主鍵防重複）。

用法：
  python3 hkjc_db_import.py --stable 蔡約翰 [--db 路徑]
  python3 hkjc_db_import.py --csv hkjc_syndicates_20261215.csv
  python3 hkjc_db_import.py --stable 蔡約翰 --csv 團體.csv
  python3 hkjc_db_import.py --racecard 2027/01/01 ST 11
  python3 hkjc_db_import.py --racecard 2027/01/01 ST        # 全日
  python3 hkjc_db_import.py --programme                     # 全季賽事編排（預設2026/27）
  python3 hkjc_db_import.py --programme 2026/27

來源：馬會 listbystable（廄內馬名單）、馬匹往績頁（近三季）、
傷患紀錄頁（ovehorse）、晨操紀錄頁（trackworkresult）＋試閘結果頁（btresult）、
排位表（racecard，含配備變動同優先參賽次序：+王牌、*優先出賽）、
今季賽期表（fixture 逐月日曆）＋分級賽頁（補一/二/三級賽名同獎金）。
編排表 programme_seq 係賽期表分組次序（按班次排列），唔係實際場次；
race_no 要排位公布先知，編排階段留空，唔好同 race_entries 直接用場次 join。
只用標準函式庫；逐個請求加 0.5 秒延遲，節制流量。
數據庫檔唔入公開 repo（個人分析用）。
"""
import argparse
import csv
import html as htmlmod
import os
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import date, datetime

H = {'User-Agent': 'Mozilla/5.0'}
BASE = 'https://racing.hkjc.com/zh-hk/local/information/'
DEFAULT_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'hkjc.db')
DELAY = 0.5

SCHEMA = """
CREATE TABLE IF NOT EXISTS horses(
  horse_id TEXT PRIMARY KEY, brand_no TEXT, name_zh TEXT, trainer TEXT,
  owner TEXT, age INTEGER, sex TEXT, origin TEXT, import_type TEXT,
  sire TEXT, dam TEXT, rating_current INTEGER, updated_at TEXT);
CREATE TABLE IF NOT EXISTS past_performance(
  horse_id TEXT, race_date TEXT, race_no TEXT, place TEXT, venue_course TEXT,
  distance_m INTEGER, going TEXT, race_class TEXT, draw INTEGER, rating INTEGER,
  trainer TEXT, jockey TEXT, lbw TEXT, win_odds REAL, actual_wt INTEGER,
  running_position TEXT, finish_time TEXT, declared_wt INTEGER, gear TEXT,
  PRIMARY KEY(horse_id, race_date, race_no));
CREATE TABLE IF NOT EXISTS vet_records(
  horse_id TEXT, date TEXT, detail TEXT, passed_date TEXT,
  PRIMARY KEY(horse_id, date, detail));
CREATE TABLE IF NOT EXISTS trials(
  horse_id TEXT, date TEXT, venue TEXT, distance INTEGER, group_no INTEGER,
  place TEXT, jockey TEXT, time TEXT, comment TEXT,
  PRIMARY KEY(horse_id, date, group_no));
CREATE TABLE IF NOT EXISTS syndicates(
  syndicate_zh TEXT, syndicate_en TEXT, role TEXT, name_zh TEXT,
  name_en TEXT, info_date TEXT,
  PRIMARY KEY(syndicate_zh, role, name_zh, name_en, info_date));
CREATE TABLE IF NOT EXISTS race_entries(
  race_date TEXT, venue TEXT, race_no INTEGER, horse_id TEXT,
  horse_no INTEGER, draw INTEGER, weight INTEGER, jockey TEXT, trainer TEXT,
  gear TEXT, gear_changes TEXT, priority TEXT, priority_label TEXT,
  PRIMARY KEY(race_date, venue, race_no, horse_id));
CREATE TABLE IF NOT EXISTS race_programme(
  season TEXT, race_date TEXT, venue TEXT, session TEXT, surface TEXT,
  programme_seq INTEGER, race_no INTEGER, race_name TEXT, race_class TEXT,
  distance_m INTEGER, rating_range TEXT, rating_max INTEGER, rating_min INTEGER,
  prize_money INTEGER, marker TEXT, is_cup INTEGER, track TEXT, updated_at TEXT,
  PRIMARY KEY(season, race_date, venue, programme_seq));
"""

# 練馬師中文名 -> TrainerId；頁面連結可補齊，蔡約翰係當前頁所以硬編
TRAINER_IDS = {'蔡約翰': 'SJJ'}


def get(url):
    time.sleep(DELAY)
    req = urllib.request.Request(url, headers=H)
    return urllib.request.urlopen(req, timeout=30).read().decode('utf-8', 'ignore')


def cells(row):
    return [htmlmod.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', c))).strip()
            for c in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]


def _int(v):
    m = re.search(r'-?\d+', str(v or ''))
    return int(m.group()) if m else None


def _float(v):
    try:
        return float(str(v).strip())
    except (ValueError, AttributeError):
        return None


def _iso_ddmmyy(v):
    d, m, y = (int(x) for x in v.split('/'))
    return f'{2000 + y:04d}-{m:02d}-{d:02d}'


def _iso_ddmmyyyy(v):
    if not v or v == '--':
        return v or ''
    try:
        d, m, y = (int(x) for x in v.split('/'))
        return f'{y:04d}-{m:02d}-{d:02d}'
    except ValueError:
        return v


def trainer_id(name):
    if name in TRAINER_IDS:
        return TRAINER_IDS[name]
    page = get(BASE + 'trainerprofile?trainerid=SJJ&season=Current')
    for tid, tname in re.findall(
            r'trainerprofile\?trainerid=([A-Z]+)&(?:amp;)?season=Current"[^>]*>([^<]+)</a>', page):
        TRAINER_IDS[tname.strip()] = tid
    if name not in TRAINER_IDS:
        raise SystemExit(f'搵唔到練馬師「{name}」嘅 TrainerId，已知：{sorted(TRAINER_IDS)}')
    return TRAINER_IDS[name]


def stable_horses(trainer):
    tid = trainer_id(trainer)
    page = get(BASE + f'listbystable?trainerid={tid}')
    seen, out = set(), []
    for hid, name in re.findall(r'horseid=(HK_\d+_[A-Z]\d+)"[^>]*>([^<]+)</a>', page):
        if hid not in seen:
            seen.add(hid)
            out.append((hid, name.strip()))
    return out


BT_CACHE = {}


def trial_detail(date_str, name):
    """試閘結果頁補名次/時間/評語；同日結果快取。"""
    if date_str not in BT_CACHE:
        BT_CACHE[date_str] = get(BASE + f'btresult?Date={date_str}')
    for brow in re.findall(r'<tr[^>]*>(.*?)</tr>', BT_CACHE[date_str], re.S):
        if name in brow:
            bcs = cells(brow)
            if len(bcs) >= 10 and name in bcs[0]:
                return bcs[3].lstrip('0') or bcs[3], bcs[7], bcs[9]
    return '', '', ''


def import_horse(conn, hid, name, trainer):
    brand = hid.rsplit('_', 1)[-1]
    page = get(BASE + f'horse?horseid={hid}')
    info, starts = {}, []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        cs = cells(row)
        if len(cs) == 3 and cs[1] == ':':
            info[cs[0]] = cs[2]
        if len(cs) >= 18 and re.fullmatch(r'\d{2}/\d{2}/\d{2}', cs[2] or ''):
            starts.append(cs[:18])
    origin_age = info.get('出生地 / 馬齡', '')
    origin, _, age = origin_age.partition('/')
    sex = info.get('毛色 / 性別', '').partition('/')[2].strip()
    conn.execute(
        'INSERT INTO horses VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) '
        'ON CONFLICT(horse_id) DO UPDATE SET brand_no=excluded.brand_no,'
        'name_zh=excluded.name_zh,trainer=excluded.trainer,owner=excluded.owner,'
        'age=excluded.age,sex=excluded.sex,origin=excluded.origin,'
        'import_type=excluded.import_type,sire=excluded.sire,dam=excluded.dam,'
        'rating_current=excluded.rating_current,updated_at=excluded.updated_at',
        (hid, brand, name, info.get('練馬師', trainer), info.get('馬主', ''),
         _int(age), sex, origin.strip(), info.get('進口類別', ''),
         info.get('父系', ''), info.get('母系', ''),
         _int(info.get('現時評分')), datetime.now().isoformat(timespec='seconds')))
    n_pp = 0
    for cs in starts:
        cur = conn.execute(
            'INSERT OR REPLACE INTO past_performance VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (hid, _iso_ddmmyy(cs[2]), cs[0], cs[1], cs[3], _int(cs[4]), cs[5],
             cs[6], _int(cs[7]), _int(cs[8]), cs[9], cs[10], cs[11],
             _float(cs[12]), _int(cs[13]), cs[14], cs[15], _int(cs[16]), cs[17]))
        n_pp += cur.rowcount
    vet_page = get(BASE + f'ovehorse?horseid={hid}')
    n_vet = 0
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', vet_page, re.S):
        cs = cells(row)
        if len(cs) == 3 and re.fullmatch(r'\d{2}/\d{2}/\d{4}', cs[0] or ''):
            cur = conn.execute('INSERT OR IGNORE INTO vet_records VALUES(?,?,?,?)',
                               (hid, _iso_ddmmyyyy(cs[0]), cs[1], _iso_ddmmyyyy(cs[2])))
            n_vet += cur.rowcount
    tw_page = get(BASE + f'trackworkresult?horseid={hid}')
    n_trial = n_comment = 0
    trial_rows = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', tw_page, re.S):
        cs0 = cells(row)
        if len(cs0) == 5 and cs0[1] == '試閘':
            trial_rows.append(cs0)
    # 晨操頁由近至舊；只為最近3次試閘補名次/時間/評語，控制請求量
    for idx, cs in enumerate(trial_rows):
        mm = re.search(r'第(\d+)組 \(([^)]+)\) (\d+)M', cs[3])
        if not mm:
            continue
        place, ttime, comment = trial_detail(cs[0], name) if idx < 3 else ('', '', '')
        cur = conn.execute(
            'INSERT OR REPLACE INTO trials VALUES(?,?,?,?,?,?,?,?,?)',
            (hid, _iso_ddmmyyyy(cs[0]), cs[2], int(mm.group(3)), int(mm.group(1)),
             place, mm.group(2), ttime, comment))
        n_trial += cur.rowcount
        n_comment += 1 if comment else 0
    conn.commit()
    return len(starts), n_vet, n_trial, n_comment


def import_syndicates_csv(conn, path):
    n = 0
    with open(path, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            cur = conn.execute(
                'INSERT OR IGNORE INTO syndicates VALUES(?,?,?,?,?,?)',
                (r.get('syndicate_zh', ''), r.get('syndicate_en', ''),
                 r.get('role', ''), r.get('name_zh', ''), r.get('name_en', ''),
                 r.get('info_date', '')))
            n += cur.rowcount
    conn.commit()
    return n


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


def racecard_runners(date, venue, race_no):
    """排位表正選馬（27欄行）；後備馬係另一張細表，唔入庫。"""
    page = get(BASE + f'racecard?racedate={date}&Racecourse={venue}&RaceNo={race_no}')
    out = []
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        m = re.search(r'horseid=(HK_\d+_[A-Z]\d+)"[^>]*>([^<]+)</a>', row)
        if not m:
            continue
        cs = cells(row)
        if len(cs) == 27:  # 正選
            out.append(dict(hid=m.group(1), name=m.group(2), no=_int(cs[0]),
                            weight=_int(cs[5]), jockey=cs[6], draw=_int(cs[8]),
                            trainer=cs[9], priority=cs[20], gear=cs[22]))
    out.sort(key=lambda r: r['no'] or 0)
    return out


def import_racecard(conn, date, venue, race_no=None):
    """入排位表到 race_entries；race_no=None 即全日（逐場至冇正選為止）。"""
    iso_date = date.replace('/', '-')
    races = [race_no] if race_no else list(range(1, 13))
    total = 0
    for rn in races:
        runners = racecard_runners(date, venue, rn)
        if not runners:
            if race_no:
                raise SystemExit(f'{date} {venue} 第{rn}場搵唔到正選馬，檢查日期/場地/場次')
            if total:
                break  # 全日：場次連續，冇正選即完
            continue
        for r in runners:
            conn.execute(
                'INSERT OR REPLACE INTO race_entries VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (iso_date, venue, rn, r['hid'], r['no'], r['draw'], r['weight'],
                 r['jockey'], r['trainer'], r['gear'],
                 '、'.join(gear_changes(r['gear'])), r['priority'],
                 priority_label(r['priority'])))
        conn.commit()
        total += len(runners)
        ace = sum(1 for r in runners if '+' in r['priority'])
        pri = sum(1 for r in runners if '*' in r['priority'])
        chg = sum(1 for r in runners if gear_changes(r['gear']))
        print(f'{iso_date} {venue} 第{rn}場 入庫 {len(runners)} 匹'
              f'（王牌{ace}、優先出賽{pri}、配備變動{chg}）', flush=True)
    if not total:
        raise SystemExit(f'{date} {venue} 全日搵唔到正選馬，檢查日期/場地')
    return total


# ---- 全季賽事編排（fixture 賽期表）----
FIXTURE_BASE = 'https://racing.hkjc.com/zh-hk/local/information/fixture'
PATTERN_URLS = ['https://racing.hkjc.com/zh-hk/international-racing/index',
                'https://racing.hkjc.com/zh-hk/international-racing/g2-g3-races/index']
CLASS_NAMES = {'1': '第一班', '2': '第二班', '3': '第三班', '4': '第四班',
               '5': '第五班', 'G1': '一級賽', 'G2': '二級賽', 'G3': '三級賽',
               '4YO': '四歲馬經典賽事系列', '3R': '第三班（條件限制）',
               '4R': '第四班（條件限制）'}
SESSION_NAMES = {'day': '日賽', 'dusk': '黃昏賽', 'night': '夜賽'}
SURFACE_NAMES = {'turf': '草地', 'awt': '全天候', 'mixed': '混合'}
# 四歲馬經典賽事系列（馬會公布）：日期 -> (賽名, 獎金)
FOUR_YO = {'2027-01-31': ('香港經典一哩賽', 14000000),
           '2027-02-28': ('香港經典盃', 14000000),
           '2027-03-21': ('香港打吡大賽', 28000000)}


def programme_prize(cls, distance, race_date, pattern):
    """獎金：班次賽跟賽期表圖例；分級賽跟分級賽頁；查唔到留空唔估。"""
    if cls in ('G1', 'G2', 'G3'):
        hit = pattern.get((race_date, distance, CLASS_NAMES[cls]))
        if hit:
            return hit[1]
        return {'G2': 5350000, 'G3': 4200000}.get(cls)  # G1每場唔同，冇配對就空
    if cls == '4YO':
        return FOUR_YO.get(race_date, (None, None))[1]
    base = cls.rstrip('R')
    if base == '1':
        return 4075000 if distance >= 1600 else 3720000
    if base == '2':
        return 3120000 if distance >= 1600 else 2840000
    if base == '3':
        return 2050000 if distance >= 1600 else 1860000
    if base == '4':
        return 1170000
    if base == '5':
        return 875000
    return None


def pattern_races():
    """分級賽頁：{(日期, 途程, 級別): (賽名, 獎金)}。頁面內容係跳脫HTML，
    而且有註解咗嘅欄位，要先清註解先逐行解析，唔係會漏行。"""
    out = {}
    for url in PATTERN_URLS:
        page = get(url).replace('\\u003c', '<').replace('\\u003e', '>') \
            .replace('\\"', '"').replace('\\n', ' ')
        page = re.sub(r'<!--.*?-->', ' ', page, flags=re.S)
        for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
            cs = cells(row)
            if len(cs) >= 5 and re.fullmatch(r'\d{2}/\d{2}/\d{4}', cs[0] or ''):
                d, m, y = cs[0].split('/')
                prize = None
                pm = re.search(r'\$([\d.]+)M', cs[4])
                if pm:
                    prize = int(float(pm.group(1)) * 1000000)
                out[(f'{y}-{m}-{d}', _int(cs[3]), cs[2])] = (cs[1], prize)
    return out


def import_programme(conn, season):
    """全季編排入 race_programme；重跑先刪該季再入，反映取消/更改。"""
    m = re.fullmatch(r'(\d{4})/(\d{2})', season or '')
    if not m:
        raise SystemExit('馬季格式要 YYYY/YY，例如 2026/27')
    start = int(m.group(1))
    months = [(start, mm) for mm in range(9, 13)] + [(start + 1, mm) for mm in range(1, 8)]
    pattern = pattern_races()
    rows, failures, cancelled = [], [], []
    for year, month in months:
        try:
            page = get(f'{FIXTURE_BASE}?calyear={year}&calmonth={month:02d}')
        except Exception as e:
            failures.append((f'{year}-{month:02d}', repr(e)))
            continue
        for td in re.findall(r'<td class="calendar">(.*?)</td>', page, re.S):
            day_m = re.search(r'f_fs14">\s*(\d+)', td)
            imgs = re.findall(r'fixture/([A-Za-z0-9_]+)\.gif', td)
            if not day_m or not imgs:
                continue
            race_date = f'{year}-{month:02d}-{int(day_m.group(1)):02d}'
            venue = {'st': 'ST', 'hv': 'HV', 'ch': 'CH'}.get(imgs[0], imgs[0].upper())
            session = SESSION_NAMES.get(imgs[1], imgs[1]) if len(imgs) > 1 else ''
            surface = SURFACE_NAMES.get(imgs[2], imgs[2]) if len(imgs) > 2 else ''
            seq = 0
            for block in re.findall(r'<p>(.*?)</p>', td, re.S):
                dm = re.search(r'(\d{3,4})\((\d+)\)\s*(-[A-Z])?', block)
                if not dm:
                    continue
                distance, count = int(dm.group(1)), int(dm.group(2))
                marker = (dm.group(3) or '').lstrip('-')
                b_imgs = re.findall(r'fixture/([A-Za-z0-9_]+)\.gif', block)
                cls = next((x[6:] for x in b_imgs if x.startswith('class_')), '')
                track = '全天候' if 'awt' in b_imgs else '草地'
                rating = ''
                rm = re.search(r'</span>\s*<span>([^<]*)</span>', block)
                if rm:
                    rating = rm.group(1).strip()
                rmax = rmin = None
                rm2 = re.fullmatch(r'(\d+)-(\d+)', rating)
                if rm2:
                    rmax, rmin = int(rm2.group(1)), int(rm2.group(2))
                elif re.fullmatch(r'\d+\+', rating):
                    rmin = int(rating[:-1])
                for _ in range(count):
                    seq += 1
                    name = ''
                    if cls in ('G1', 'G2', 'G3'):
                        name = pattern.get((race_date, distance, CLASS_NAMES[cls]),
                                           ('', None))[0]
                    elif cls == '4YO':
                        name = FOUR_YO.get(race_date, ('', None))[0]
                    rows.append((season, race_date, venue, session, surface, seq,
                                 None, name, CLASS_NAMES.get(cls, cls), distance,
                                 rating, rmax, rmin,
                                 programme_prize(cls, distance, race_date, pattern),
                                 marker, 1 if marker == 'C' else 0, track,
                                 datetime.now().isoformat(timespec='seconds')))
            if seq == 0:
                if race_date < date.today().isoformat():
                    cancelled.append((race_date, venue))
                else:
                    # 詳情未公布：先入賽日格（seq=0），分級賽已知嘅照入
                    rows.append((season, race_date, venue, session, surface, 0,
                                 None, '編排未公布', '', None, '', None, None,
                                 None, '', 0, '',
                                 datetime.now().isoformat(timespec='seconds')))
                    pseq = 90
                    for (pdate, pdist, pcls), (pname, pprize) in sorted(pattern.items()):
                        if pdate == race_date:
                            pseq += 1
                            rows.append((season, race_date, venue, session, surface,
                                         pseq, None, pname, pcls, pdist, '', None,
                                         None, pprize, 'C', 1, '草地',
                                         datetime.now().isoformat(timespec='seconds')))
    conn.execute('DELETE FROM race_programme WHERE season=?', (season,))
    conn.executemany('INSERT INTO race_programme VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     rows)
    conn.commit()
    meetings = sorted({(r[1], r[2]) for r in rows})
    detailed = [r for r in rows if 0 < r[5] <= 90]
    print(f'{season} 編排入庫：賽日 {len(meetings)}、已公布場次 {len(detailed)}、'
          f'覆蓋 {meetings[0][0]} 至 {meetings[-1][0]}'
          f'（詳情公布至 {max(r[1] for r in detailed)}，之後賽日先入格）')
    if cancelled:
        print('有賽日格但冇場次（取消）：', cancelled)
    if failures:
        print('失敗月份：', failures)
    return len(meetings), len(rows), failures



def main():
    ap = argparse.ArgumentParser(description='HKJC SQLite 匯入（逐個馬房）')
    ap.add_argument('--stable', help='練馬師中文名，例如 蔡約翰')
    ap.add_argument('--csv', help='團體名單 CSV 路徑')
    ap.add_argument('--racecard', nargs='+', metavar='ARG',
                    help='排位表入庫：日期 場地 [場次]，例如 2027/01/01 ST 11；'
                         '唔俾場次即全日')
    ap.add_argument('--programme', nargs='?', const='2026/27', metavar='SEASON',
                    help='全季賽事編排入庫，預設 2026/27')
    ap.add_argument('--db', default=os.path.normpath(DEFAULT_DB), help='數據庫路徑')
    args = ap.parse_args()
    if not args.stable and not args.csv and not args.racecard and not args.programme:
        ap.error('要俾 --stable、--csv、--racecard 或 --programme')
    conn = sqlite3.connect(args.db)
    conn.executescript(SCHEMA)
    if args.programme:
        import_programme(conn, args.programme)
    if args.racecard:
        if len(args.racecard) not in (2, 3):
            ap.error('--racecard 要俾：日期 場地 [場次]')
        rc_date = args.racecard[0].replace('-', '/')
        if not re.fullmatch(r'\d{4}/\d{2}/\d{2}', rc_date):
            ap.error('--racecard 日期格式要 YYYY/MM/DD')
        rc_venue = args.racecard[1].upper()
        if rc_venue not in ('ST', 'HV'):
            ap.error('--racecard 場地要 ST 或 HV')
        rc_race = _int(args.racecard[2]) if len(args.racecard) == 3 else None
        if len(args.racecard) == 3 and not rc_race:
            ap.error('--racecard 場次要係數字')
        import_racecard(conn, rc_date, rc_venue, rc_race)
    if args.csv:
        print(f'團體 CSV 匯入 {import_syndicates_csv(conn, args.csv)} 行（新行）')
    if args.stable:
        horses = stable_horses(args.stable)
        print(f'{args.stable} 廄現役馬 {len(horses)} 匹，開始逐匹入庫…', flush=True)
        tot = [0, 0, 0, 0]
        failures = []
        for i, (hid, name) in enumerate(horses, 1):
            try:
                stats = import_horse(conn, hid, name, args.stable)
                tot = [a + b for a, b in zip(tot, stats)]
                print(f'[{i}/{len(horses)}] {name} 往績{stats[0]} 傷病{stats[1]} '
                      f'試閘{stats[2]}（評語{stats[3]}）', flush=True)
            except Exception as e:  # 單匹失敗唔停全廄
                failures.append((name, hid, repr(e)))
                print(f'[{i}/{len(horses)}] {name} 失敗：{e!r}', flush=True)
        print(f'完成：馬匹 {len(horses) - len(failures)}/{len(horses)}，'
              f'往績 {tot[0]} 行、傷病新行 {tot[1]}、試閘 {tot[2]} 行（有評語 {tot[3]}）')
        if failures:
            print('失敗清單：', failures)
    for t in ('horses', 'past_performance', 'vet_records', 'trials', 'syndicates',
              'race_entries', 'race_programme'):
        print(t, conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
    conn.close()


if __name__ == '__main__':
    main()
