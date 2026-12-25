# -*- coding: utf-8 -*-
"""면적키 읽기 — 실거래 파일의 면적키(전용면적) 끝에 붙은 글자를 한 곳에서만 해석합니다.

  매매  '84.97'  보통 거래     '84.97d'  직거래
  전세  '84.97'  구분 모름(2021.6 이전 계약, 아직 다시 받지 않은 달)
        '84.97n' 신규 계약     '84.97r'  갱신 계약            (2026.12 추가)

예전 화면·프로그램은 끝 글자를 무시하고 숫자만 읽으므로(parseFloat) 섞여 있어도 괜찮습니다.
"""


def parse(ak):
    """'84.97d' → (84.97, 'd')   글자가 없으면 (84.97, '')"""
    s = str(ak)
    i = len(s)
    while i and s[i - 1].isalpha():
        i -= 1
    return float(s[:i]), s[i:]


def area(ak):
    return parse(ak)[0]


def g_of(ak):
    """평형(전용㎡ 정수). 읽을 수 없으면 None"""
    try:
        return int(parse(ak)[0])
    except ValueError:
        return None


def is_direct(ak):
    return parse(ak)[1] == 'd'


def rent_kind(ak):
    """전세 구분: 'n' 신규 · 'r' 갱신 · '' 모름"""
    k = parse(ak)[1]
    return k if k in ('n', 'r') else ''


def base(ak):
    """전세 구분 글자만 뗀 면적키 (직거래 표시 d 는 그대로) — 알림이 '구분이 새로 붙은 옛 거래'를 새 거래로 착각하지 않게"""
    s = str(ak)
    return s[:-1] if s[-1:] in ('n', 'r') else s
