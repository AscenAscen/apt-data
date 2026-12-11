# -*- coding: utf-8 -*-
"""전고점·전저점 기준 (화면의 js/data.js 의 Data.peakTrough 와 같은 규칙) — 서버 쪽 요약 파일용

같은 단지·같은 평형의 "달마다 평균 매매가"(월평균, 직거래 제외)로 찾습니다. 기간은 전국 공통.
  · 전고점 = PEAK_RANGE(2021.01~2022.12) 중 월평균이 가장 높은 달 (1건짜리 달도 인정, 같으면 나중 달)
  · 전저점 = 전고점 다음 달 ~ TROUGH_TO(2024.12): 앞뒤 달을 묶은 3개월 평균이 가장 낮은 구간을 고른 뒤,
             그 앞뒤 한 달 안에서 실제 월평균이 가장 낮은 달 (같으면 먼저 달)
  · 최근   = 가장 최근에 거래가 있던 달의 월평균 (하락률·상승률의 기준)
기간을 바꾸려면 js/config.js 의 PEAK_RANGE · TROUGH_TO 와 아래 숫자를 함께 바꾸세요.
"""
PEAK_RANGE = (202101, 202212)
TROUGH_TO = 202412


def ym_add(ym, k):
    t = (ym // 100) * 12 + (ym % 100) - 1 + k
    return (t // 12) * 100 + (t % 12) + 1


def peak_trough(trades):
    """trades = [(계약일 YYYYMMDD, 금액 만원), …]  (순서 상관없음, 직거래는 미리 빼 주세요)
    → {'peak': (연월, 월평균, 건수) 또는 None, 'trough': …, 'recent': …}"""
    mp = {}
    for d, p in trades:
        if not p or p <= 0:
            continue
        o = mp.setdefault(d // 100, [0, 0])
        o[0] += p
        o[1] += 1
    yms = sorted(mp)
    avg = lambda ym: mp[ym][0] / mp[ym][1]
    one = lambda ym: (ym, int(avg(ym) + 0.5), mp[ym][1])      # 반올림(0.5 올림) — 화면(Math.round)과 같게

    pk = None
    for ym in yms:
        if PEAK_RANGE[0] <= ym <= PEAK_RANGE[1] and (pk is None or avg(ym) >= avg(pk)):
            pk = ym
    tr = None
    if pk is not None:
        lo, hi = ym_add(pk, 1), TROUGH_TO

        def win(ym):
            s = n = 0
            for k in (-1, 0, 1):
                x = ym_add(ym, k)
                if lo <= x <= hi and x in mp:
                    s += mp[x][0]
                    n += mp[x][1]
            return s / n if n else None

        c, cw = None, None
        for ym in yms:
            if lo <= ym <= hi:
                w = win(ym)
                if cw is None or w < cw:
                    c, cw = ym, w
        if c is not None:
            for k in (-1, 0, 1):
                x = ym_add(c, k)
                if lo <= x <= hi and x in mp and (tr is None or avg(x) < avg(tr)):
                    tr = x
    return {
        'peak': one(pk) if pk is not None else None,
        'trough': one(tr) if tr is not None else None,
        'recent': one(yms[-1]) if yms else None,
    }
