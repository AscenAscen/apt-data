#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""네이버 단지 목록 가볍게 → data/naver/search.json   (배포할 때마다 만들어 배포에만 넣음, 저장소에는 커밋하지 않음)

  단지 이름 검색이 켜질 때 지역 파일 107개(압축 3.7MB)를 모두 받던 것을, 검색·지도 핀에 필요한 칸만 모은 파일 하나(압축 0.9MB)로 바꿉니다.
  평형 목록(p)은 넣지 않음 → 평형이 필요할 때 화면이 그 지역 파일(data/naver/{지역}.json) 하나만 받음

  { v: 1, r: { 지역코드: { 동: [ [네이버번호, 이름, 종류, 지번, 세대수, 연도, 위도, 경도, 연결] ] } } }
    종류: 아파트(A01)면 ''   ·   위도 = 30 + 값/100000   ·   경도 = 120 + 값/100000
    연결: 0 없음 · 1 = '동|지번|이름' 그대로 · 글자 = '동|지번|이 글자' · 목록 = [[지역코드(같으면 0), 단지키], …]"""
import glob, json, os, sys

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')


def pack(it, code):
    nm, dn, j, a = it.get('nm') or '', it.get('dn') or '', it.get('j') or '', it.get('a') or []
    pre = f'{dn}|{j}|'
    if not a: link = 0
    elif len(a) == 1 and a[0][0] == code and str(a[0][1]).startswith(pre):
        x = a[0][1][len(pre):]; link = 1 if x == nm else x
    else: link = [[0 if c == code else c, k] for c, k in a]
    ua = str(it.get('ua') or '')[:4]
    return dn, [it.get('n'), nm, '' if it.get('t') == 'A01' else (it.get('t') or ''), j, int(it.get('hh') or 0), int(ua) if ua.isdigit() else 0,
                round((float(it.get('y') or 30) - 30) * 1e5), round((float(it.get('x') or 120) - 120) * 1e5), link]


def main(base=None):
    base = base or DATA; out, n = {}, 0
    for f in sorted(glob.glob(os.path.join(base, 'naver', '*.json'))):
        name = os.path.basename(f)[:-5]
        if not name.isdigit(): continue
        try: d = json.load(open(f, encoding='utf-8'))
        except ValueError: continue
        code = str(d.get('code') or name); g = out.setdefault(code, {})
        for it in d.get('items') or []:
            dn, row = pack(it, code); g.setdefault(dn, []).append(row); n += 1
    if not out: print('네이버 단지 목록이 없어 search.json 을 만들지 않습니다.'); return
    with open(os.path.join(base, 'naver', 'search.json'), 'w', encoding='utf-8') as fp:
        json.dump({'v': 1, 'n': n, 'r': out}, fp, ensure_ascii=False, separators=(',', ':'))
    print(f'네이버 검색용 목록: {len(out)}개 지역 · {n}개 단지')


if __name__ == '__main__': main(sys.argv[1] if len(sys.argv) > 1 else None)
