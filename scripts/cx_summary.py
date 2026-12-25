#!/usr/bin/env python3
"""단지 요약 파일 만들기 — '비슷한 단지 찾기'가 빠르게 돌도록 단지·평형마다 한 줄씩 정리합니다.
결과: data/cx/{시도코드 2자리}.json  { updated, cols, rows: [[지역코드, 단지키, 평형㎡, 연식, 세대수, 최근매매, 최근매매일, 최근전세, 전고점, 1년매매건수, 최근월평균, 최근매매층], …] }
  · 최근 매매·전고점은 직거래를 뺀 값. 전고점 = 2021~2022 월평균이 가장 높은 달의 평균 (scripts/peakrule.py, 화면과 같은 기준)
  · 최근월평균 = 가장 최근에 거래가 있던 달의 평균 (전고점 대비 % 계산용)
  · 최근 전세는 1년 안의 가장 최근 전세 거래 (없으면 null)
  · (2026.12.24) 맨 끝에 7칸 추가 — sale4·sale4D = 4층 이상 최근 매매(최근 매매가 이미 4층 이상이면 비움, 4층 이상 거래가 없으면 0),
      rentN·rentND = 신규 계약 최근 전세(1년 안), trough = 전저점 월평균, s6·r6 = 최근 3달 평균 ÷ 그 앞 3달 평균(%) 매매·전세
  · (2026.12) 랜드마크 판도 이 파일로 먼저 그립니다 → 최근매매층(saleF)을 맨 끝에 추가, 전고점·최근월평균은 만원 단위 정수
  · 커밋하지 않고 배포할 때마다 새로 만듭니다 (.github/workflows 의 '단지 요약 만들기' 단계) → 저장소 크기가 늘지 않음
  · 1년 동안 매매가 한 건도 없고 2년 안에도 없는 평형은 뺌 (거래가 끊긴 평형)
  · 세대수는 data/kapt/{지역}.json (K-apt 엑셀) + data/bldg/{지역}.json (건축물대장) 에서
사용법: python scripts/cx_summary.py   (자동 수집 때 함께 실행됩니다)"""
import json, os, sys, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peakrule import peak_trough
import akey as AK
from collections import defaultdict
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data'); OUT = os.path.join(DATA, 'cx')
FROM_Y = 2020
COLS = ['code', 'key', 'g', 'year', 'hh', 'sale', 'saleD', 'rent', 'peak', 'n12', 'recent', 'saleF', 'sale4', 'sale4D', 'rentN', 'rentND', 'trough', 's6', 'r6']

def hh_map(code, data=None):
    """단지키 → [세대수, …]  K-apt 먼저, 없거나 여러 단지를 묶은 값('g')이면 건축물대장 세대수로"""
    data = data or DATA
    try: hh = json.load(open(os.path.join(data, 'kapt', code + '.json'), encoding='utf-8')).get('m', {})
    except Exception: hh = {}
    try: bm = json.load(open(os.path.join(data, 'bldg', code + '.json'), encoding='utf-8')).get('m', {})   # 건축물대장 (scripts/bldg.py)
    except Exception: bm = {}
    for k, v in bm.items():
        cur = hh.get(k)
        if v and v[0] and (not cur or not cur[0] or (len(cur) > 4 and cur[4] == 'g')): hh[k] = [v[0], v[3], '', '', 'b']
    return hh

def change6(ts, a, b, need=2):
    """[(날짜, 가격)…] 의 최근 3달(a 이후) 평균 ÷ 그 앞 3달(b~a) 평균 − 1 (%).  두 기간 모두 need 건 이상일 때만"""
    x = [p for d, p in ts if d >= a]; y = [p for d, p in ts if b <= d < a]
    return round((sum(x) / len(x)) / (sum(y) / len(y)) * 100 - 100, 1) if len(x) >= need and len(y) >= need else None

def load(kind, code):
    d, res = os.path.join(DATA, kind, code), {}
    if not os.path.isdir(d): return res
    for f in os.listdir(d):
        if f.endswith('.json') and f[:4].isdigit() and int(f[:4]) >= FROM_Y:
            try: res[int(f[:4])] = json.load(open(os.path.join(d, f), encoding='utf-8'))
            except Exception: pass
    return res

def each(ymap):
    for y, yd in ymap.items():
        for key, areas in yd.items():
            for ak, flat in areas.items():
                ar, mark = AK.parse(ak); g = int(ar)
                for i in range(0, len(flat), 3):
                    yield key, g, mark, y * 10000 + flat[i], flat[i + 2], flat[i + 1]

def main():
    regions = json.load(open(os.path.join(DATA, 'regions.json'), encoding='utf-8'))
    today = dt.date.today(); d12 = int((today - dt.timedelta(days=365)).strftime('%Y%m%d')); d24 = int((today - dt.timedelta(days=730)).strftime('%Y%m%d'))
    ago = lambda n: int((today - dt.timedelta(days=n)).strftime('%Y%m%d')); d3, d6 = ago(92), ago(184)
    by_sido = defaultdict(list)
    for code, *_ in regions:
        sale = load('sale', code)
        if not sale: continue
        rent = load('rent', code)
        try: years = json.load(open(os.path.join(DATA, 'index', code + '.json'), encoding='utf-8')).get('c', {})
        except Exception: years = {}
        hh = hh_map(code)
        s = {}                                               # (키, 평형) → [최근일, 최근가, 거래 목록, 1년건수, 최근층, 4층↑ 최근일, 4층↑ 최근가, 4층↑ 최근 반년 거래]
        for key, g, mark, d, p, fl in each(sale):
            if mark == 'd': continue
            x = s.setdefault((key, g), [0, None, [], 0, None, 0, None, []])
            if d >= x[0]: x[0], x[1], x[4] = d, p, fl        # 같은 날이면 나중 거래 (화면과 같게)
            x[2].append((d, p))
            if d >= d12: x[3] += 1
            if not fl or fl >= 4:                            # 층을 모르면 저층으로 보지 않음
                if d >= x[5]: x[5], x[6] = d, p
                if d >= d6: x[7].append((d, p))
        r, rn, r6 = {}, {}, {}                               # 최근 전세 · 최근 신규 전세 · 최근 반년 전세(표시 포함)
        for key, g, mark, d, p, _fl in each(rent):
            if d < d12: continue
            k = (key, g); x = r.get(k)
            if not x or d > x[0]: r[k] = (d, p)
            if mark == 'n':
                x = rn.get(k)
                if not x or d >= x[0]: rn[k] = (d, p)
            if d >= d6: r6.setdefault(k, []).append((d, p, mark))
        for (key, g), (d, p, ts, n12, fl, d4, p4, ts6) in s.items():
            if d < d24: continue
            h = hh.get(key)
            pt = peak_trough(ts)
            rnd = lambda v: int(v + 0.5) if v is not None else None   # 화면(Math.round)과 같게 반올림
            peak, rec = (rnd(pt['peak'][1]) if pt['peak'] else None), (rnd(pt['recent'][1]) if pt['recent'] else None)
            low = bool(fl) and fl < 4                             # 최근 거래가 저층일 때만 4층 이상 값을 따로 적음 (파일을 작게)
            new = rn.get((key, g)) or (None, None); l6 = r6.get((key, g)) or []
            l6n = [(a, b) for a, b, m in l6 if m == 'n']; c6 = change6(l6n, d3, d6)
            by_sido[code[:2]].append([code, key, g, years.get(key) or None, (h[0] if h else None), p, d, (r.get((key, g)) or (0, None))[1], peak, n12, rec, fl,
                                      (p4 or 0) if low else None, (d4 or None) if low else None, new[1], new[0], rnd(pt['trough'][1]) if pt['trough'] else None,
                                      change6(ts6, d3, d6), c6 if c6 is not None else change6([(a, b) for a, b, m in l6], d3, d6)])
    os.makedirs(OUT, exist_ok=True)
    n = 0
    for sd, rows in by_sido.items():
        for r in rows:                                           # 뒤쪽 빈칸은 떼어 파일을 작게 (화면은 없는 칸을 빈칸으로 봄)
            while len(r) > 12 and r[-1] is None: r.pop()
        rows.sort(key=lambda r: (r[0], r[1], r[2]))             # 순서를 늘 같게 → 내용이 같으면 파일도 같아서 휴대폰·PC 가 다시 받지 않음
        up = str(max((r[6] for r in rows), default=0))           # 만든 시각 대신 가장 최근 거래일 (같은 이유)
        with open(os.path.join(OUT, sd + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'updated': up, 'cols': COLS, 'rows': rows}, f, ensure_ascii=False, separators=(',', ':'))
        n += len(rows)
    print(f'단지 요약 저장: {len(by_sido)}개 시도 · {n}개 단지·평형')

if __name__ == '__main__': main()
