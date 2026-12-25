#!/usr/bin/env python3
"""월간 요약 만들기 — data/sale·rent 의 실거래 자료로 지난달(와 이번 달 현재까지)의 요약을 data/monthly_summary.json 에 적습니다.
  · 지역별: 매매 건수, 전용 84·59㎡ 평균 매매가·전세가, 투자금(매매-전세)
  · 전월 대비(2026.12 바뀜): 두 달 모두 거래된 같은 단지·같은 평형끼리만 비교 (4층 이상, 직거래 제외).
      예전 방식(그달 거래의 단순 평균끼리 빼기)은 그달 어떤 단지가 팔렸는지에 따라 방향까지 바뀌었음
        m84·m59 = 같은 단지끼리 비교한 매매 변화율(%), 뒤에 n 이 붙은 칸 = 비교에 쓴 단지·평형 수
        q84·q59 = 전세 변화율(%) — 신규 계약끼리 비교할 짝이 5개 이상이면 신규만, 아니면 전체
        (d84 … 는 예전 방식 그대로 — 아직 옛 화면을 쓰는 곳을 위해 남겨 둠)
  · 평균 전세가: r84 = 전체, k84 = 신규 계약만(3건 이상일 때). 투자금은 k 가 있으면 k 로 계산
  · 신고가: 그 달 거래 중 같은 단지·평형의 이전 모든 거래(직거래 제외)보다 비싼 것
  · 급락: 그 달 거래가 같은 단지·평형의 직전 거래보다 10% 이상 싼 것
      둘 다 세대수로 먼저 나눠서 뽑음 → t: a 300세대 이상 · b 100~299 · c 그 밖(세대수 모름 포함) · o 직전 거래가 2년 넘은 것
  · gone: 신고가였다가 취소(해제)된 거래 (data/cancel 에서)
사용법:  python scripts/monthly_summary.py            (지난달 + 이번 달, 옛 모양으로 적힌 달이 있으면 그 달도 다시)
         python scripts/monthly_summary.py --month 202610
금액은 만원 단위입니다."""
import argparse, json, math, os, sys, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import akey as AK
from cx_summary import hh_map
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data')
OUT = os.path.join(DATA, 'monthly_summary.json')
KEEP_MONTHS = 12
TOPS = {'a': 150, 'b': 60, 'c': 30, 'o': 30}      # 세대수 묶음마다 담는 최대 건수 (지난달보다 앞선 달은 OLD_TOPS 만큼만 남김)
OLD_TOPS = {'a': 80, 'b': 30, 'c': 15, 'o': 15}
SIZES = {'84': (80, 87), '59': (55, 63)}
LOW_FLOOR = 3                                      # 이 층까지는 저층으로 보고 비교에서 뺌
OLD_DAYS = 730                                     # 직전 거래가 이보다 오래되면 'o' (오랜만의 거래라 변화가 부풀려짐)
VER = 2

def load(kind, code):
    d, res = os.path.join(DATA, kind, code), {}
    if not os.path.isdir(d): return res
    for f in sorted(os.listdir(d)):
        if f.endswith('.json'):
            try: res[int(f[:-5])] = json.load(open(os.path.join(d, f), encoding='utf-8'))
            except Exception: pass
    return res

def trades(ymap):
    """(날짜, 단지키, 면적㎡, 표시(d 직거래·n 신규·r 갱신), 가격, 층) 을 날짜순으로"""
    out = []
    for y, ydata in ymap.items():
        for key, areas in ydata.items():
            for ak, flat in areas.items():
                area, mark = AK.parse(ak)
                for i in range(0, len(flat), 3):
                    out.append((y * 10000 + flat[i], key, area, mark, flat[i + 2], flat[i + 1]))
    out.sort()
    return out

def bucket(area):
    for k, (lo, hi) in SIZES.items():
        if lo <= area < hi: return k
    return None

def avg(v): return round(sum(v) / len(v)) if v else None

def prev_month(m):
    y, mm = divmod(m, 100)
    return (y - 1) * 100 + 12 if mm == 1 else m - 1

def days_between(a, b):
    f = lambda n: dt.date(n // 10000, n // 100 % 100, n % 100)
    try: return (f(b) - f(a)).days
    except ValueError: return 0

def region_stats(sale, rent, month):
    s = {k: [] for k in SIZES}; r = {k: [] for k in SIZES}; nw = {k: [] for k in SIZES}; n = 0
    for d, key, area, mark, price, fl in sale:
        if d // 100 != month or mark == 'd': continue
        n += 1; b = bucket(area)
        if b: s[b].append(price)
    for d, key, area, mark, price, fl in rent:
        if d // 100 != month: continue
        b = bucket(area)
        if b:
            r[b].append(price)
            if mark == 'n': nw[b].append(price)
    o = {'n': n}
    for k in SIZES:
        o['s' + k], o['r' + k] = avg(s[k]), avg(r[k])
        o['k' + k] = avg(nw[k]) if len(nw[k]) >= 3 else None
        rr = o['k' + k] or o['r' + k]
        o['inv' + k] = o['s' + k] - rr if o['s' + k] and rr else None
    return o

def pair_change(ts, month, pm, low=True, marks=None):
    """같은 단지·같은 평형끼리 비교한 변화율(%) → {평형묶음: (변화율, 짝 수, 로그비 목록)}.  짝마다 그달 평균 ÷ 앞달 평균, 기하평균으로 묶음"""
    cur, prv = {}, {}
    for d, key, area, mark, price, fl in ts:
        m = d // 100
        if m not in (month, pm) or mark == 'd' or (low and fl and fl <= LOW_FLOOR): continue
        if marks and mark not in marks: continue
        b = bucket(area)
        if not b: continue
        o = (cur if m == month else prv).setdefault((b, key, int(area)), [0, 0]); o[0] += price; o[1] += 1
    logs = {k: [] for k in SIZES}
    for k, (s1, n1) in cur.items():
        p = prv.get(k)
        if not p: continue
        x = (s1 / n1) / (p[0] / p[1])
        if 0.67 <= x <= 1.5: logs[k[0]].append(math.log(x))            # 한 달에 1.5배·3분의 2 넘게 바뀐 짝은 특수 거래로 보고 뺌
    return logs

def pct_of(l): return round((math.exp(sum(l) / len(l)) - 1) * 100, 1) if l else None

def summarize(months, regions):
    res = {m: {'regions': {}, 'highs': [], 'drops': [], 'gone': [], '_z': {}} for m in months}
    lo_m = min(months)
    for code, sido, sgg, *_ in regions:
        sale = trades(load('sale', code)); rent = trades(load('rent', code))
        if not sale: continue
        hh = hh_map(code)
        last = {}                      # (단지키, 평형) → [최고가, 직전가, 직전일]
        hist = {}                      # (단지키, 평형) → [(날짜, 가격)] — 취소된 신고가 찾기용
        def row(key, g, price, prev, d, pd, pct):
            dong, jibun, *nm = key.split('|'); h = (hh.get(key) or [None])[0]
            old = pd and days_between(pd, d) > OLD_DAYS
            t = 'o' if old else 'a' if (h or 0) >= 300 else 'b' if (h or 0) >= 100 else 'c'
            return {'code': code, 'sgg': f'{sido} {sgg}', 'dong': dong, 'name': '|'.join(nm), 'j': jibun, 'g': g, 'price': price, 'prev': prev, 'd': d, 'pd': pd, 'pct': pct, 'hh': h, 't': t}
        for d, key, area, mark, price, fl in sale:
            if mark == 'd': continue
            m = d // 100; k = (key, int(area)); st = last.get(k)
            if m in res and st:
                if price > st[0]: res[m]['highs'].append(row(key, int(area), price, st[0], d, st[2], round((price / st[0] - 1) * 100, 1)))
                if price <= st[1] * 0.9: res[m]['drops'].append(row(key, int(area), price, st[1], d, st[2], round((price / st[1] - 1) * 100, 1)))
            if st: st[0] = max(st[0], price); st[1] = price; st[2] = d
            else: last[k] = [price, price, d]
            hist.setdefault(k, []).append((d, price))
        try: can = json.load(open(os.path.join(DATA, 'cancel', code + '.json'), encoding='utf-8'))
        except Exception: can = {}
        for ym, rows in can.items():
            m = int(ym)
            if m not in res: continue
            for key, ak, mmdd, fl, price, cd in rows:
                area, mark = AK.parse(ak); d = (m // 100) * 10000 + mmdd
                if mark == 'd': continue
                prev = [p for dd, p in hist.get((key, int(area)), []) if dd < d]
                if prev and price > max(prev):
                    x = row(key, int(area), price, max(prev), d, None, round((price / max(prev) - 1) * 100, 1)); x['cd'] = cd
                    res[m]['gone'].append(x)
        for m in months:
            pm = prev_month(m)
            o = {'name': f'{sido} {sgg}', **region_stats(sale, rent, m)}
            if m > lo_m or len(months) == 1:
                ls = pair_change(sale, m, pm)
                ln = pair_change(rent, m, pm, low=False, marks=('n',)); la = pair_change(rent, m, pm, low=False)
                for k in SIZES:
                    lr = ln[k] if len(ln[k]) >= 5 else la[k]
                    o['m' + k], o['m' + k + 'n'] = pct_of(ls[k]), len(ls[k])
                    o['q' + k], o['q' + k + 'n'] = pct_of(lr), len(lr)
                    z = res[m]['_z'].setdefault(sido, {})
                    z.setdefault('m' + k, []).extend(ls[k]); z.setdefault('q' + k, []).extend(lr)
            res[m]['regions'][code] = o
    for m in months:
        for kind, rev in (('highs', True), ('drops', False)):
            all_ = sorted(res[m][kind], key=lambda x: -x['pct'] if rev else x['pct']); left = dict(TOPS); keep = []
            for x in all_:
                if left[x['t']] > 0: left[x['t']] -= 1; keep.append(x)
            res[m][kind] = keep; res[m][kind + 'N'] = {t: sum(1 for x in all_ if x['t'] == t) for t in TOPS}     # 뽑기 전 전체 건수
        res[m]['gone'] = sorted(res[m]['gone'], key=lambda x: (-(x['hh'] or 0) // 300, -x['pct']))[:80]
        res[m]['sido'] = {sd: {**{k: pct_of(v) for k, v in z.items()}, **{k + 'n': len(v) for k, v in z.items()}} for sd, z in res[m].pop('_z').items()}
    return res

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--month', type=int, action='append'); a = ap.parse_args()
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date(); cur = now.year * 100 + now.month
    regions = json.load(open(os.path.join(DATA, 'regions.json'), encoding='utf-8'))
    old = {}
    if os.path.exists(OUT):
        try: old = json.load(open(OUT, encoding='utf-8')).get('months', {})
        except Exception: old = {}
    targets = a.month or [prev_month(cur), cur]
    if not a.month:                                       # 옛 모양(전월 대비를 단순 평균으로 적은 달)은 한 번만 새 방식으로 다시 계산
        targets = sorted(set(targets) | {int(m) for m, v in old.items() if v.get('v') != VER})
    need = sorted(set(targets) | {prev_month(m) for m in targets})
    res = summarize(need, regions)
    for m in targets:
        pm = prev_month(m)
        for code, row in res[m]['regions'].items():       # 예전 방식의 전월 대비(금액)도 남겨 둠
            p = res[pm]['regions'].get(code) or {}
            for k in ('s84', 's59', 'inv84', 'inv59'):
                row['d' + k] = row[k] - p[k] if row.get(k) is not None and p.get(k) is not None else None
        old[str(m)] = {'v': VER, **{k: res[m][k] for k in ('regions', 'highs', 'drops', 'highsN', 'dropsN', 'gone', 'sido')}}
    keep = sorted(old, reverse=True)[:KEEP_MONTHS]
    for m in keep[2:]:                                    # 오래된 달은 목록을 짧게 (파일이 계속 커지지 않게)
        for kind in ('highs', 'drops'):
            left = dict(OLD_TOPS); rows = []
            for x in old[m].get(kind) or []:
                if left.get(x.get('t'), 0) > 0: left[x['t']] -= 1; rows.append(x)
            old[m][kind] = rows
        old[m]['gone'] = (old[m].get('gone') or [])[:30]
    months = {m: old[m] for m in keep}
    try: same = json.load(open(OUT, encoding='utf-8')).get('months') == json.loads(json.dumps(months))
    except Exception: same = False
    if same: print('월간 요약: 바뀐 내용 없음 (파일을 다시 쓰지 않음)'); return
    out = {'updated': dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime('%Y-%m-%d %H:%M'), 'unit': '만원', 'months': months}
    with open(OUT, 'w', encoding='utf-8') as f: json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print('저장:', OUT, ', '.join(f"{m}: 신고가 {len(old[m]['highs'])} 급락 {len(old[m]['drops'])}" for m in keep[:2]), f'· 다시 계산한 달 {len(targets)}개')

if __name__ == '__main__': main()
