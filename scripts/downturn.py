#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""지난 하락장 성적표 → data/down/{시도 앞2자리}.json   (외부 호출 없음. 이미 받아 둔 실거래 파일만 읽습니다)

  단지·평형마다 두 번의 하락장에서 얼마나 떨어졌고 언제 되찾았는지를 적습니다.
    1차 = 2007~2010년 사이 가장 높았던 달 → 2015년까지 가장 낮았던 달
    2차 = 2021~2022년 사이 가장 높았던 달 → 2024년까지 가장 낮았던 달
  · 값은 앞뒤 한 달을 합친 3달 평균 (그 3달에 거래가 3건 이상일 때만). 4층 이상만, 직거래 제외 (거래 유형은 2021.11 이후만 알 수 있음)
  · 되찾은 달 = 바닥을 지난 뒤 3달 평균이 처음으로 옛 고점 이상이 된 달

  rows = [지역코드, 단지키, 전용㎡, 1차 하락률%, 1차 고점, 1차 바닥, 1차 되찾은 달, 2차 하락률%, 2차 고점, 2차 바닥, 2차 되찾은 달]
         달은 202110 처럼 연월. 자료가 모자라면 빈칸(null), 아직 못 되찾았으면 되찾은 달이 0
  지난 일이라 거의 바뀌지 않으므로 한 달에 한 번만 다시 만듭니다.
사용:  python scripts/downturn.py            (이번 달에 이미 만들었으면 바로 끝남)
       python scripts/downturn.py --force"""
import collections, datetime as dt, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import akey as AK

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data'); OUT = os.path.join(DATA, 'down')
FROM_YEAR = 2006
FIRST = ((200701, 201012), 201512, 8, 12)      # (고점을 찾는 기간, 바닥을 찾는 끝, 고점 기간에 필요한 달 수, 바닥 기간에 필요한 달 수)
SECOND = ((202101, 202212), 202412, 3, 3)
COLS = ['code', 'key', 'g', 'd1', 'p1', 't1', 'r1', 'd2', 'p2', 't2', 'r2']


def idx(ym): return ym // 100 * 12 + ym % 100 - 1
def ym_of(i): return i // 12 * 100 + i % 12 + 1


def load(code):
    """(단지키, 전용㎡) → {달번호: [금액합, 건수]}"""
    res = {}
    d = os.path.join(DATA, 'sale', code)
    if not os.path.isdir(d): return res
    for f in sorted(os.listdir(d)):
        if not f.endswith('.json') or int(f[:4]) < FROM_YEAR: continue
        y = int(f[:4])
        for key, areas in json.load(open(os.path.join(d, f), encoding='utf-8')).items():
            for ak, flat in areas.items():
                ar, mark = AK.parse(ak)
                if mark == 'd': continue
                m = res.setdefault((key, int(ar)), {})
                for i in range(0, len(flat), 3):
                    if flat[i + 1] and flat[i + 1] < 4: continue
                    o = m.setdefault(y * 12 + flat[i] // 100 - 1, [0, 0]); o[0] += flat[i + 2]; o[1] += 1
    return res


def smooth(m):
    """달마다 앞뒤 한 달을 합친 평균 (3건 이상일 때만)"""
    o = {}
    for k in m:
        s = n = 0
        for d in (-1, 0, 1):
            x = m.get(k + d)
            if x: s += x[0]; n += x[1]
        if n >= 3: o[k] = s / n
    return o


def fall(s, rule):
    (a, b), end, need1, need2 = rule
    lo, hi, e = idx(a), idx(b), idx(end)
    top = [k for k in s if lo <= k <= hi]
    if len(top) < need1: return [None] * 4
    pk = max(top, key=lambda k: (s[k], -k))
    low = [k for k in s if pk <= k <= e]
    if len(low) < need2: return [None] * 4
    tr = min(low, key=lambda k: (s[k], k))
    if tr == pk: return [0, ym_of(pk), ym_of(tr), ym_of(pk)]
    rec = min((k for k in s if k > tr and s[k] >= s[pk]), default=None)
    return [round((s[tr] / s[pk] - 1) * 100, 1), ym_of(pk), ym_of(tr), ym_of(rec) if rec is not None else 0]


def main():
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))); month = now.strftime('%Y-%m')
    regions = json.load(open(os.path.join(DATA, 'regions.json'), encoding='utf-8'))
    have = os.path.join(OUT, regions[0][0][:2] + '.json')
    if '--force' not in sys.argv and os.path.exists(have):
        try:
            if json.load(open(have, encoding='utf-8')).get('asOf') == month: print('하락장 성적표: 이번 달에 이미 만듦'); return
        except ValueError: pass
    by = collections.defaultdict(list)
    for code, *_ in regions:
        for (key, g), m in load(code).items():
            s = smooth(m)
            if not s: continue
            a, b = fall(s, FIRST), fall(s, SECOND)
            if a[0] is None and b[0] is None: continue
            by[code[:2]].append([code, key, g] + a + b)
    os.makedirs(OUT, exist_ok=True); n = 0
    for sd, rows in by.items():
        rows.sort(key=lambda r: (r[0], r[1], r[2]))
        with open(os.path.join(OUT, sd + '.json'), 'w', encoding='utf-8') as f:
            f.write('{"asOf":%s,"cols":%s,"rows":[\n' % (json.dumps(month), json.dumps(COLS)))
            f.write(',\n'.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) for r in rows)); f.write('\n]}\n')
        n += len(rows)
    print(f'하락장 성적표 저장: {len(by)}개 시도 · {n}개 단지·평형')


if __name__ == '__main__': main()
