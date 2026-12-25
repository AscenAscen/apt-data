#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
금리·미분양 (시장 신호 탭) — 통계청 KOSIS 에 올라오는 한국은행·국토교통부 통계 → data/macro.json   (한 달에 한 번 바뀜)

  1) 기준금리 · 주택담보대출 금리(예금은행 신규취급액)   한국은행(301)
  2) 미분양 주택 · 준공 후 미분양 (시군구, 호)           국토교통부(116)

  · 키: 인구이동과 같은 KOSIS_API_KEY
  · 통계표 번호는 아래 후보를 차례로 써 보고, 모두 안 되면 KOSIS 통합검색에서 이름으로 찾습니다. 찾은 표·항목·예시는 data/macro_status.json 에 남습니다.
  · 처음 36개월, 그다음부터 최근 4개월만 다시 받아 합칩니다. 일부만 실패해도 받은 것은 저장합니다.

결과  data/macro.json
  { asOf, rate: { base: [[연월, %]…], mort: [[연월, %]…] }, unsold: { 이름: [[연월, 호]…] }, after: { 이름: [[연월, 호]…] }, map: { 지역코드: 이름 } }
  이름 = '서울'(시도 합계) · '서울 강남구' · '경기 수원시'(구가 나뉜 시는 시 단위로만 나오기도 함) · '전국'
사용:  KOSIS_API_KEY=... python scripts/macro.py [--full]
"""
import datetime, json, os, re, sys, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import migration as M

DATA = M.DATA
OUT, STATUS = os.path.join(DATA, "macro.json"), os.path.join(DATA, "macro_status.json")
SEARCH = "https://kosis.kr/openapi/statisticsSearch.do"
KEEP = 60                                                       # 달 수
# (이름표, 후보 통계표, 검색어, 기관번호, 표 이름에 있어야 할 말, 분류 수)
JOBS = [
    ("base", [("301", "DT_722Y001"), ("301", "DT_028Y001")], "한국은행 기준금리", "301", ("금리",), 1),
    ("mort", [("301", "DT_121Y006"), ("301", "DT_005Y003")], "예금은행 대출금리 신규취급액", "301", ("대출금리",), 1),
    ("unsold", [("116", "DT_MLTM_2082")], "시군구별 미분양현황", "116", ("미분양",), 2),
    ("after", [("116", "DT_MLTM_5328")], "공사완료후 미분양현황", "116", ("완료", "미분양"), 2),
]


def search(key, word, org, must):
    q = {"method": "getList", "apiKey": key, "searchNm": word, "orgId": org, "format": "json", "jsonVD": "Y", "resultCount": "20"}
    try:
        js = json.loads(M.http_get(SEARCH + "?" + urllib.parse.urlencode(q)))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in js if isinstance(js, list) else []:
        nm = str(r.get("TBL_NM") or "")
        if str(r.get("ORG_ID")) == org and all(w in nm for w in must):
            out.append((org, str(r.get("TBL_ID"))))
    return out


def fnum(v):
    s = re.sub(r"[^\d\-.]", "", str(v or ""))
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def names_of(r):
    return [str(r.get("C%d_NM" % k) or "").strip() for k in range(1, 6)] + [str(r.get("ITM_NM") or "").strip()]


def rate_series(rows, want, avoid=()):
    """행 이름에 want 가 들어 있는 줄만 → {연월: %}.  여러 갈래면 이름이 가장 짧은(전체) 것"""
    by = {}
    for r in rows:
        ns = names_of(r); hit = next((n for n in ns if want in re.sub(r"\s", "", n)), None)
        if not hit or any(a in " ".join(ns) for a in avoid):
            continue
        ym, v = M.num(r.get("PRD_DE")), fnum(r.get("DT"))
        if ym and v is not None and 0 <= v < 30:
            by.setdefault("|".join(n for n in ns if n), {})[ym] = round(v, 2)
    if not by:
        return {}, ""
    nm = min(by, key=lambda k: (len(k), k))
    return by[nm], nm


TOTAL = ("계", "합계", "소계", "전체", "총계")


def unsold_series(rows):
    """시도·시군구 두 분류 → {'서울 강남구': {연월: 호}}"""
    out = {}
    for r in rows:
        a, b = re.sub(r"\s", "", str(r.get("C1_NM") or "")), str(r.get("C2_NM") or "").strip()
        ym, v = M.num(r.get("PRD_DE")), fnum(r.get("DT"))
        if not a or not ym or v is None:
            continue
        sd = "전국" if a in ("전국",) + TOTAL else M.SIDO_SHORT.get(a, re.sub(r"(특별자치시|특별자치도|특별시|광역시|도)$", "", a)[:2])
        if re.sub(r"\s", "", b) in TOTAL or not b or re.sub(r"\s", "", b) == a:
            nm = sd
        elif sd == "전국":
            continue
        else:
            nm = "%s %s" % (sd, re.sub(r"\s+", " ", b))
        out.setdefault(nm, {})[ym] = int(round(v))
    return out


def region_map(regions, names):
    """지역코드 → 미분양 통계의 이름 (구까지 있으면 구, 없으면 시)"""
    flat = {re.sub(r"\s", "", n): n for n in names}
    out = {}
    for code, sido, sgg, *_ in regions:
        sd = M.SIDO_SHORT.get(sido, sido[:2])
        for t in (sgg, sgg.split()[0]) + ((sgg.split()[-1],) if len(sgg.split()) > 1 else ()):
            n = flat.get(re.sub(r"\s", "", "%s%s" % (sd, t)))
            if n:
                out[code] = n; break
    return out


def merge(old, new):
    m = {int(k): v for k, v in (old or [])}
    m.update(new)
    return [[k, m[k]] for k in sorted(m)][-KEEP:]


def main():
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    st = {"asOf": now.strftime("%Y-%m-%d %H:%M"), "ok": False, "errors": [], "notes": [], "tables": {}, "got": {}}
    key = (os.environ.get("KOSIS_API_KEY") or "").strip()
    if not key:
        st["errors"].append("KOSIS_API_KEY 가 설정되지 않았습니다."); M.save(STATUS, st, indent=1); print(st["errors"][0]); return 0
    old = {}
    if os.path.exists(OUT) and "--full" not in sys.argv:
        try: old = json.load(open(OUT, encoding="utf-8"))
        except Exception: old = {}
    last = M.ym_add(now.year * 100 + now.month, -1)
    out = {"asOf": now.strftime("%Y-%m-%d"), "rate": dict(old.get("rate") or {}), "unsold": dict(old.get("unsold") or {}), "after": dict(old.get("after") or {}), "map": old.get("map") or {}}
    good = 0
    for tag, cands, word, org, must, base in JOBS:
        had = out["rate"].get(tag) if tag in ("base", "mort") else out[tag]
        months = M.month_list(last, 5 if had else 37)
        sub = {"errors": [], "notes": [], "tables": {}}
        try:
            rows = M.fetch_table(key, cands, months, base, sub, tag)
            if not rows:
                more = [c for c in search(key, word, org, must) if c not in cands][:4]
                if more: rows = M.fetch_table(key, more, months, base, sub, tag)
        except M.KosisError as e:
            sub["errors"].append(str(e)); rows = []
        st["notes"] += sub["notes"]; st["tables"].update(sub["tables"])
        n = 0
        if rows and tag in ("base", "mort"):
            ser, nm = rate_series(rows, "기준금리") if tag == "base" else rate_series(rows, "주택담보대출")
            if ser: out["rate"][tag] = merge(out["rate"].get(tag), ser); n = len(ser); st["tables"].setdefault(tag, {})["picked"] = nm
        elif rows:
            ser = unsold_series(rows)
            for nm, s in ser.items(): out[tag][nm] = merge(out[tag].get(nm), s)
            n = len(ser)
        st["got"][tag] = n
        if n: good += 1
        else: st["errors"].append("%s: 받지 못했습니다 (%s)" % (word, "; ".join(sub["errors"])[:300] or "맞는 줄 없음"))
    try: regions = json.load(open(os.path.join(DATA, "regions.json"), encoding="utf-8"))
    except Exception: regions = []
    if out["unsold"]: out["map"] = region_map(regions, set(out["unsold"]) | set(out["after"]))
    st["ok"] = good == len(JOBS); st["partial"] = 0 < good < len(JOBS)
    if good: M.save(OUT, out)
    M.save(STATUS, st, indent=1)
    print("[금리·미분양] %s%s" % (" · ".join("%s %d" % (k, v) for k, v in st["got"].items()), " · " + " / ".join(st["errors"]) if st["errors"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
