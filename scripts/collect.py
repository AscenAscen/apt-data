#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
국토교통부 아파트 실거래가(매매·전세) 수집기
=================================================
GitHub Actions 가 정해진 시각마다 이 파일을 실행합니다. (직접 실행할 필요 없음)

하는 일
  1) [갱신]   최근 달(이번 달·지난달)의 실거래를 다시 받아 최신 상태로 유지
  2) [과거수집] 아직 받지 못한 과거 달을 최근 → 과거 순서로 조금씩 채움 (최대 20년)
  3) [늦은 취소] 4~13달 전 매매도 지역마다 한 달에 한 번 다시 받아, 늦게 취소(해제)된 거래를 지움 (2026.12)
  4) [새 항목]  전세 신규·갱신 구분(2021.6~), 매매 동·등기·법인(2023.1~)을 넣으려고 이미 받은 달을 한 번씩 다시 받음 (2026.12)

만드는 파일
  data/sale · data/rent/{지역}/{연도}.json   실거래 (전세 면적키 끝 n=신규 · r=갱신, 매매 d=직거래 → scripts/akey.py)
  data/salex/{지역}/{연도}.json              매매 덧붙임 { 단지키: { 면적키: [월일,층,금액,동,표시, …] } }  표시 1 등기 · 2 매수법인 · 4 매도법인 · 8/16 그 밖(공공기관 등)
  data/cancel/{지역}.json                    취소된 매매 { 연월: [[단지키,면적키,월일,층,금액,해제일], …] }  최근 18달
  data/wolse.json                            지역·달별 [전세 건수, 월세 건수]

안정장치 (국토부 API 가 불안정해도 데이터가 망가지지 않도록)
  - 하루 호출 한도를 넘지 않게 "1회 실행당 최대 호출 수" 를 제한
  - 한 번에 1건씩 천천히 호출 (호출 사이 0.3초 쉼)
  - 실패하면 3번까지 간격을 늘려가며 재시도
  - 연속으로 실패하면 잠시 쉬었다 다시 시도하고, 그래도 안 되면(=API 장애) 중단 후 다음 실행 때 이어서
  - 하루 호출 수를 기록해 여러 번 실행해도 일일 한도를 넘지 않음
  - 응답이 비정상적으로 적으면(기존보다 급감) 기존 데이터를 덮어쓰지 않음
  - 어디까지 받았는지 data/state.json 에 기록 → 항상 이어받기

설정은 아래 "설정" 부분의 숫자만 바꾸면 됩니다.
"""
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

# ───────────────────────────── 설정 ─────────────────────────────
def _env_int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default

DAILY_MAX_PER_API = _env_int("DAILY_MAX_PER_API", 9500)  # 하루(한국시간) API별 최대 호출 수 — 포털 일일 트래픽 10,000 보다 조금 적게
MAX_CALLS_PER_API = _env_int("MAX_CALLS_PER_API", 9500)  # 1회 실행당 API별 최대 호출 수 (하루 합계는 위 숫자를 넘지 않음)
MAX_MINUTES = _env_int("MAX_MINUTES", 100)               # 1회 실행 최대 시간(분)
DELAY_SEC = 0.2                                          # 호출 사이 쉬는 시간(초)
RETRY = 2                                                # 실패 시 재시도 횟수
TIMEOUT_SEC = 20
MAX_CONSECUTIVE_FAIL = 8                                 # 연속 실패가 이만큼 쌓이면 잠시 쉼
COOLDOWN_SEC = 120                                       # 쉬는 시간(초)
MAX_COOLDOWNS = 5                                        # 이만큼 쉬어도 계속 실패하면 이번 실행은 중단
ROWS_PER_PAGE = 1000
START_YM = {"sale": 200601, "rent": 201101}              # 수집 시작 연월 (매매 2006~, 전월세 2011~ 제공)
PRIORITY_FROM_YM = 202001                                # 이 연월 이후를 먼저 수집 (전고점/전저점 계산용)
DEEP_MONTHS = (4, 13)                                    # 늦은 취소 확인: 몇 달 전 ~ 몇 달 전 매매를 다시 볼지 (지역마다 한 달에 한 번)
RE_FROM = {"rent": 202106, "sale": 202301}               # 새 항목을 넣으려고 다시 받을 범위 (전월세 신고제 2021.6~, 등기·동 정보 2023.1~)
CANCEL_KEEP_MONTHS = 18                                  # 취소 거래를 담아 두는 기간

API_URL = {
    "sale": "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev",
    "rent": "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent",
}
# ────────────────────────────────────────────────────────────────

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
KST = dt.timezone(dt.timedelta(hours=9))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import akey as AK  # noqa: E402  (면적키 해석)


class QuotaExceeded(Exception):
    """오늘 호출 한도 초과 → 해당 API 는 오늘 그만"""


class KeyProblem(Exception):
    """인증키 문제 → 전체 중단"""


class TempError(Exception):
    """일시 오류 → 재시도"""


# ───────────────────────── 파일 입출력 ─────────────────────────
def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_text_atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def write_json(path, obj, by_line=False):
    """by_line=True 이면 최상위 키마다 한 줄 → git 변경분이 작아짐"""
    if by_line and isinstance(obj, dict):
        lines = [
            json.dumps(k, ensure_ascii=False) + ":" + json.dumps(obj[k], ensure_ascii=False, separators=(",", ":"))
            for k in sorted(obj)
        ]
        text = "{\n" + ",\n".join(lines) + "\n}\n"
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=1) + "\n"
    write_text_atomic(path, text)


def year_path(kind, code, year):
    return os.path.join(DATA, kind, code, "%d.json" % year)


def load_regions():
    rows = []
    with open(os.path.join(ROOT, "config", "regions.csv"), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            code = (r.get("code") or "").strip()
            if len(code) == 5 and code.isdigit():
                rows.append({"code": code, "sido": r["sido"].strip(), "sgg": r["sigungu"].strip(),
                             "tier": int((r.get("tier") or "2").strip() or 2)})
    return rows


# ───────────────────────── API 호출 ─────────────────────────
def _service_key():
    key = (os.environ.get("MOLIT_API_KEY") or "").strip()
    if not key:
        raise KeyProblem("MOLIT_API_KEY 가 설정되지 않았습니다. (GitHub → Settings → Secrets 에 등록)")
    # 공공데이터포털의 Encoding 키(% 포함)는 그대로, Decoding 키는 인코딩해서 사용
    return key if "%" in key else urllib.parse.quote(key, safe="")


def _http_get(url):
    """테스트에서 바꿔 끼울 수 있도록 분리"""
    req = urllib.request.Request(url, headers={"User-Agent": "apt-dashboard-collector/1.0", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as res:
        return res.read().decode("utf-8", errors="replace")


def _parse(body):
    """→ (items[dict], totalCount). 오류면 예외."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        low = body[:300].lower()
        if "limited" in low or "quota" in low or "too many" in low:
            raise QuotaExceeded(body[:100])
        if "unauthorized" in low or "forbidden" in low or "not registered" in low:
            raise KeyProblem(body[:100])
        raise TempError("XML 아님: " + body[:100].replace("\n", " "))

    if root.tag == "OpenAPI_ServiceResponse":  # 포털 게이트웨이 오류
        code = (root.findtext(".//returnReasonCode") or "").strip()
        msg = (root.findtext(".//returnAuthMsg") or root.findtext(".//errMsg") or "").strip()
        if code == "22":
            raise QuotaExceeded(msg)
        if code in ("20", "30", "31", "32"):
            raise KeyProblem("%s (코드 %s)" % (msg, code))
        raise TempError("%s (코드 %s)" % (msg, code))

    rc = (root.findtext("header/resultCode") or "").strip()
    msg = (root.findtext("header/resultMsg") or "").strip()
    if rc in ("03",):  # 데이터 없음
        return [], 0
    if rc == "22":
        raise QuotaExceeded(msg)
    if rc in ("20", "30", "31", "32"):
        raise KeyProblem("%s (코드 %s)" % (msg, rc))
    if rc not in ("00", "000"):
        raise TempError("%s (코드 %s)" % (msg, rc))

    items = [{c.tag: (c.text or "").strip() for c in it} for it in root.iter("item")]
    try:
        total = int((root.findtext("body/totalCount") or "0").strip() or 0)
    except ValueError:
        total = len(items)
    return items, total


class Api:
    def __init__(self, used_today=None):
        self.key = _service_key()
        self.calls = {"sale": 0, "rent": 0}
        self.closed = {}  # kind → 이유 (한도 도달 등)
        used_today = used_today or {}
        # 이번 실행에서 쓸 수 있는 호출 수 = min(1회 한도, 하루 한도 - 오늘 이미 쓴 양)
        self.budget = {k: min(MAX_CALLS_PER_API, DAILY_MAX_PER_API - int(used_today.get(k, 0))) for k in ("sale", "rent")}
        for k, v in self.budget.items():
            if v <= 0:
                self.closed[k] = "오늘 호출 한도(%d)를 이미 사용" % DAILY_MAX_PER_API
        self.server_quota_hit = set()
        self.ok = {"sale": 0, "rent": 0}      # 성공한 호출 수
        self.months = {"sale": 0, "rent": 0}  # 받은 달 수 (한 달이 여러 쪽으로 나뉘면 호출 수가 더 많음)

    def available(self, kind):
        return kind not in self.closed

    def _one(self, kind, code, ym, page):
        if self.calls[kind] >= self.budget[kind]:
            self.closed[kind] = "이번 실행 호출 한도(%d) 도달" % self.budget[kind]
            raise QuotaExceeded(self.closed[kind])
        url = "%s?serviceKey=%s&LAWD_CD=%s&DEAL_YMD=%d&pageNo=%d&numOfRows=%d" % (
            API_URL[kind], self.key, code, ym, page, ROWS_PER_PAGE)
        last = None
        for attempt in range(RETRY + 1):
            if attempt:
                time.sleep(3 * attempt)  # 3초, 6초
            self.calls[kind] += 1
            time.sleep(DELAY_SEC)
            try:
                out = _parse(_http_get(url))
                self.ok[kind] += 1
                return out
            except QuotaExceeded as e:
                self.closed[kind] = "일일 호출 한도 초과: %s" % e
                self.server_quota_hit.add(kind)
                raise
            except KeyProblem as e:
                if self.ok[kind]:   # 방금까지 잘 되던 키가 거절됨 → 키 문제가 아니라 한도 초과로 봄
                    self.closed[kind] = "서버가 요청을 거절(일일 한도 초과로 추정): %s" % e
                    self.server_quota_hit.add(kind)
                    raise QuotaExceeded(self.closed[kind])
                raise
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    self.closed[kind] = "일일 호출 한도 초과(HTTP 429)"
                    self.server_quota_hit.add(kind)
                    raise QuotaExceeded(self.closed[kind])
                if e.code in (401, 403):
                    if self.ok[kind]:
                        self.closed[kind] = "서버가 요청을 거절(HTTP %d, 일일 한도 초과로 추정)" % e.code
                        self.server_quota_hit.add(kind)
                        raise QuotaExceeded(self.closed[kind])
                    raise KeyProblem("HTTP %d — 인증키 또는 활용신청 상태를 확인하세요" % e.code)
                last = TempError("HTTP %d" % e.code)
            except TempError as e:
                last = e
            except Exception as e:  # 타임아웃, 연결 끊김 등
                last = TempError("%s: %s" % (type(e).__name__, e))
        raise last

    def month(self, kind, code, ym):
        """한 지역·한 달 전체(페이지 모두) → items"""
        items, page = [], 1
        while True:
            got, total = self._one(kind, code, ym, page)
            items.extend(got)
            if not got or len(items) >= total or page >= 300:
                self.months[kind] += 1
                return items
            page += 1


# ───────────────────────── 변환/저장 ─────────────────────────
def _num(s):
    s = (s or "").replace(",", "").strip()
    try:
        return int(float(s))
    except ValueError:
        return None


def _yymmdd(s):
    """'26.05.20' 또는 '2026-05-20' → 20260520 (없으면 0)"""
    d = "".join(c for c in (s or "") if c.isdigit())
    return int("20" + d) if len(d) == 6 else int(d[:8]) if len(d) >= 8 else 0


def party_flag(v, buyer):
    """매수·매도자 구분 → 표시값 (개인·빈칸 = 0)"""
    s = (v or "").strip()
    if not s or "개인" in s:
        return 0
    if "법인" in s:
        return 2 if buyer else 4
    return 8 if buyer else 16


def to_records(kind, items, extra=None):
    """API 항목 → [(단지키, 면적키, 월일, 층, 금액만원)], {단지키: 건축년도}
    extra(사전)를 주면 덧붙임 자료도 담아 줌: x=매매 동·등기·법인, c=취소된 매매, j·w=전세·월세 건수"""
    recs, built = [], {}
    if extra is not None:
        extra.update({"x": [], "c": [], "j": 0, "w": 0})
    for it in items:
        gone = False
        if kind == "sale":
            gone = bool((it.get("cdealType") or "").strip())   # 해제(취소)된 거래 → 실거래에서는 빼고 따로 적어 둠
            price = _num(it.get("dealAmount"))
        else:
            if (_num(it.get("monthlyRent")) or 0) > 0:   # 월세 제외 → 전세만 (건수는 셈)
                if extra is not None:
                    extra["w"] += 1
                continue
            price = _num(it.get("deposit"))
        name = (it.get("aptNm") or "").strip()
        month, day = _num(it.get("dealMonth")), _num(it.get("dealDay"))
        try:
            area = float(it.get("excluUseAr") or 0)
        except ValueError:
            area = 0
        if not name or not price or not month or not day or area <= 0:
            continue
        key = "%s|%s|%s" % ((it.get("umdNm") or "").strip(), (it.get("jibun") or "").strip(), name)
        akey = ("%.2f" % area).rstrip("0").rstrip(".")
        floor = _num(it.get("floor")) or 0
        if kind == "sale":
            if "직" in (it.get("dealingGbn") or ""):
                akey += "d"                               # 직거래 표시
        else:
            ct = it.get("contractType") or ""             # 2021.6 이후 계약부터 있음
            akey += "r" if "갱신" in ct else "n" if "신규" in ct else ""
        if gone:
            if extra is not None:
                extra["c"].append((key, akey, month * 100 + day, floor, price, _yymmdd(it.get("cdealDay"))))
            continue
        recs.append((key, akey, month * 100 + day, floor, price))
        if extra is not None:
            if kind == "rent":
                extra["j"] += 1
            else:
                dong = (it.get("aptDong") or "").strip()
                fl = (1 if (it.get("rgstDate") or "").strip() else 0) | party_flag(it.get("buyerGbn"), True) | party_flag(it.get("slerGbn"), False)
                if dong or fl:
                    extra["x"].append((key, akey, month * 100 + day, floor, price, dong[:12], fl))
        by = _num(it.get("buildYear"))
        if by:
            built[key] = by
    return recs, built


def count_month(ydata, month):
    n = 0
    for areas in ydata.values():
        for flat in areas.values():
            n += sum(1 for i in range(0, len(flat), 3) if flat[i] // 100 == month)
    return n


def merge_month(ydata, month, recs, w=3):
    """ydata = {단지키: {면적키: [월일,층,금액, 월일,층,금액, ...]}} 에서 해당 월을 통째로 교체 (w = 거래 하나의 칸 수)"""
    for key in list(ydata):
        areas = ydata[key]
        for akey in list(areas):
            flat = areas[akey]
            kept = []
            for i in range(0, len(flat), w):
                if flat[i] // 100 != month:
                    kept.extend(flat[i:i + w])
            if kept:
                areas[akey] = kept
            else:
                del areas[akey]
        if not areas:
            del ydata[key]
    for rec in recs:
        ydata.setdefault(rec[0], {}).setdefault(rec[1], []).extend(rec[2:])
    for areas in ydata.values():
        for akey, flat in areas.items():
            tri = sorted(tuple(flat[i:i + w]) for i in range(0, len(flat), w))
            areas[akey] = [v for t in tri for v in t]


_WOLSE = {"d": None, "dirty": False}      # data/wolse.json 을 한 번만 읽고, 실행 끝(과 중간 저장)에 한 번만 씀


def wolse_set(code, ym, j, w):
    if _WOLSE["d"] is None:
        _WOLSE["d"] = read_json(os.path.join(DATA, "wolse.json"), {"r": {}})
    r = _WOLSE["d"].setdefault("r", {}).setdefault(code, {})
    if r.get(str(ym)) != [j, w]:
        r[str(ym)] = [j, w]
        _WOLSE["dirty"] = True


def wolse_flush():
    if _WOLSE["d"] is not None and _WOLSE["dirty"]:
        d = _WOLSE["d"]
        out = {"asOf": dt.datetime.now(KST).strftime("%Y-%m-%d"), "r": {c: dict(sorted(v.items())) for c, v in sorted(d["r"].items())}}
        write_text_atomic(os.path.join(DATA, "wolse.json"), json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n")
        _WOLSE["dirty"] = False


def save_extra(kind, code, ym, ex):
    """덧붙임 자료 저장 (실거래 저장이 끝난 뒤에만 부름)"""
    year, month = divmod(ym, 100)
    if kind == "rent":
        wolse_set(code, ym, ex["j"], ex["w"])
        return
    if ym >= RE_FROM["sale"]:
        path = os.path.join(DATA, "salex", code, "%d.json" % year)
        cur = read_json(path, {})
        before = json.dumps(cur, sort_keys=True)
        merge_month(cur, month, ex["x"], 5)
        if (cur or os.path.exists(path)) and json.dumps(cur, sort_keys=True) != before:
            write_json(path, cur, by_line=True)
    path = os.path.join(DATA, "cancel", code + ".json")
    cur = read_json(path, {})
    before = json.dumps(cur, sort_keys=True)
    rows = sorted([list(x) for x in ex["c"]], key=lambda x: (x[2], x[0], x[1], x[4]))
    if rows:
        cur[str(ym)] = rows
    else:
        cur.pop(str(ym), None)
    now = dt.datetime.now(KST)
    lo = ym_add(now.year * 100 + now.month, -CANCEL_KEEP_MONTHS)
    for k in [k for k in cur if int(k) < lo]:
        del cur[k]
    if (cur or os.path.exists(path)) and json.dumps(cur, sort_keys=True) != before:
        write_json(path, cur, by_line=True)


def save_month(kind, code, ym, items, warnings, is_update, log=None):
    year, month = divmod(ym, 100)
    ex = {}
    recs, built = to_records(kind, items, ex)
    path = year_path(kind, code, year)
    ydata = read_json(path, {})
    old_n = count_month(ydata, month)
    # 안전장치: 갱신인데 응답이 비정상적으로 줄었으면 덮어쓰지 않음
    if is_update and ((old_n >= 5 and not recs) or (old_n >= 20 and len(recs) < old_n * 0.5)):
        warnings.append("%s %s %d: 응답 %d건(기존 %d건) → 기존 유지" % (kind, code, ym, len(recs), old_n))
        return False
    before = json.dumps(ydata, sort_keys=True)
    merge_month(ydata, month, recs)
    if ydata and json.dumps(ydata, sort_keys=True) != before:
        write_json(path, ydata, by_line=True)
    # 지역 색인(단지 목록·보유 연도)
    ipath = os.path.join(DATA, "index", code + ".json")
    idx = read_json(ipath, {"c": {}, "y": {"sale": [], "rent": []}})
    changed = False
    for k, by in built.items():
        if idx["c"].get(k) != by:
            idx["c"][k] = by
            changed = True
    if ydata and year not in idx["y"][kind]:
        idx["y"][kind] = sorted(set(idx["y"][kind]) | {year})
        changed = True
    if changed:
        write_json(ipath, idx)
    if log is not None and kind == "sale" and is_update and old_n > len(recs):
        log["gone"] = log.get("gone", 0) + old_n - len(recs)          # 다시 받았더니 줄어든 매매 = 그 사이 취소된 거래
    try:
        save_extra(kind, code, ym, ex)
    except Exception as e:                                           # 덧붙임 자료 문제로 실거래 수집이 멈추지 않게
        warnings.append("%s %s %d 덧붙임 자료: %s: %s" % (kind, code, ym, type(e).__name__, e))
    return True


# ───────────────────────── 작업 계획 ─────────────────────────
def ym_add(ym, delta):
    y, m = divmod(ym, 100)
    n = y * 12 + (m - 1) + delta
    return (n // 12) * 100 + n % 12 + 1


def ym_range_desc(hi, lo):
    ym = hi
    while ym >= lo:
        yield ym
        ym = ym_add(ym, -1)


def months_between(lo, hi):
    return (hi // 100 - lo // 100) * 12 + (hi % 100 - lo % 100) + 1


def update_tasks(regions, state, today, cur):
    """오늘 다시 받을 (최근 달) 목록 — 매일 무조건 전부 받지 않고 주기를 나눔"""
    offsets_by_tier = {1: [0, -1], 2: []}        # 주요지역: 이번 달·지난달 매일
    if today.weekday() == 0:                     # 월요일: 그 외 지역도 이번 달·지난달
        offsets_by_tier[2] = [0, -1]
    if today.day in (1, 15):                     # 1일·15일: 2~3달 전도 (늦은 신고·해제 반영)
        offsets_by_tier[1] = offsets_by_tier[1] + [-2, -3]
        offsets_by_tier[2] = offsets_by_tier[2] + [-2, -3]
    tasks = []
    for r in regions:
        for off in offsets_by_tier.get(r["tier"], []):
            ym = ym_add(cur, off)
            for kind in ("sale", "rent"):
                ptr = state["ptr"][kind].get(r["code"])
                if ptr and ptr <= ym:            # 이미 받은 달만 갱신 (안 받은 달은 과거수집이 처리)
                    tasks.append((kind, r["code"], ym))
    return tasks


def deep_tasks(regions, state, today, cur):
    """늦게 취소된 매매 찾기 — 지역을 28묶음으로 나눠 하루 한 묶음씩, 4~13달 전 매매를 다시 받음 (지역마다 한 달에 한 번, 하루 약 100번 호출)"""
    slot = today.day - 1
    tasks = []
    for i, r in enumerate(regions):
        if i % 28 != slot:
            continue
        ptr = state["ptr"]["sale"].get(r["code"])
        for k in range(DEEP_MONTHS[0], DEEP_MONTHS[1] + 1):
            ym = ym_add(cur, -k)
            if ptr and ptr <= ym:
                tasks.append(("sale", r["code"], ym))
    return tasks


def recollect_tasks(regions, state, cur):
    """새 항목 다시 받기 순서: 최근 달부터, 주요지역 먼저. 한 번 받은 달은 state["re"] 에 적어 두고 다시 받지 않음"""
    re_ = state.setdefault("re", {})
    for ym in ym_range_desc(cur, min(RE_FROM.values())):
        for tier in (1, 2):
            for r in regions:
                if r["tier"] != tier:
                    continue
                for kind in ("rent", "sale"):
                    if ym < RE_FROM[kind]:
                        continue
                    ptr = state["ptr"][kind].get(r["code"])
                    if not ptr or ptr > ym:                     # 아직 처음 수집도 안 된 달은 과거수집이 새 항목까지 함께 받음
                        continue
                    done = re_.setdefault(kind, {}).get(r["code"])
                    if done is None or ym < done:
                        yield (kind, r["code"], ym)


def backfill_tasks(regions, state, cur):
    """과거수집 순서: 주요지역 2020~ → 그 외 2020~ → 주요지역 전체 → 그 외 전체 (각각 최근 달부터)"""
    for tier, floor_ym in ((1, PRIORITY_FROM_YM), (2, PRIORITY_FROM_YM), (1, 0), (2, 0)):
        group = [r for r in regions if r["tier"] == tier]
        for ym in ym_range_desc(cur, max(floor_ym, min(START_YM.values()))):
            for r in group:
                for kind in ("sale", "rent"):
                    if ym < START_YM[kind]:
                        continue
                    ptr = state["ptr"][kind].get(r["code"])
                    if ptr is None or ym < ptr:
                        yield (kind, r["code"], ym)


# ───────────────────────── 첫 화면용 요약 ─────────────────────────
def build_names(regions):
    """전국 단지 이름 목록 → data/names.json  (화면의 '전국 단지 검색'용. API 호출 없음)
       { asOf, r: { 지역코드: [단지키, …] } }   단지키 = "동|지번|단지명" """
    out, n = {}, 0
    for r in regions:
        code = r["code"]
        try:
            with open(os.path.join(DATA, "index", code + ".json"), encoding="utf-8") as f:
                keys = sorted((json.load(f).get("c") or {}).keys())
        except (OSError, ValueError):
            continue
        if keys:
            out[code] = keys
            n += len(keys)
    path = os.path.join(DATA, "names.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"asOf": dt.datetime.now(KST).strftime("%Y-%m-%d"), "n": n, "r": out}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
    return n


def build_summary(regions, today):
    """대시보드 첫 탭용 요약 → data/summary.json
       · 지역별 최근 30일 / 그 직전 30일 거래 건수, 평균가, 최고가 거래
       · 지역별 최근 30일 고가 거래 5건(매매: 전고점 포함, 전세) → 가로 막대그래프
         전고점 = scripts/peakrule.py (화면과 같은 기준: 2021~2022 월평균이 가장 높은 달)"""
    from peakrule import peak_trough
    def ymd(d):
        return d.year * 10000 + d.month * 100 + d.day
    hi, mid, lo = ymd(today), ymd(today - dt.timedelta(days=30)), ymd(today - dt.timedelta(days=60))
    peak_from_year = PRIORITY_FROM_YM // 100
    out, deals = {}, {"sale": [], "rent": []}
    for r in regions:
        code = r["code"]
        cur = {"s": 0, "sp": 0, "r": 0, "rp": 0}
        total, n, top = 0, 0, None
        peaks, recent = {}, {"sale": [], "rent": []}   # peaks[(단지키, 평형)] = 2020년 이후 매매 [(날짜, 금액)…] (직거래 제외) → 아래에서 전고점으로
        for kind in ("sale", "rent"):
            for y in (range(peak_from_year, today.year + 1) if kind == "sale" else sorted({today.year, (today - dt.timedelta(days=60)).year})):
                ydata = read_json(year_path(kind, code, y), {})
                for key, areas in ydata.items():
                    for akey, flat in areas.items():
                        ar, mark = AK.parse(akey)
                        direct, g = mark == "d", int(ar)
                        for i in range(0, len(flat), 3):
                            d, price = y * 10000 + flat[i], flat[i + 2]
                            if kind == "sale" and not direct and d <= hi:
                                peaks.setdefault((key, g), []).append((d, price))
                            if d <= lo or d > hi:
                                continue
                            is_recent = d > mid
                            if kind == "rent":
                                cur["r" if is_recent else "rp"] += 1
                                if is_recent:
                                    recent["rent"].append((price, key, g, d))
                                continue
                            cur["s" if is_recent else "sp"] += 1
                            if is_recent and not direct:
                                total += price
                                n += 1
                                recent["sale"].append((price, key, g, d))
                                if top is None or price > top[3]:
                                    parts = key.split("|")
                                    top = [parts[0], "|".join(parts[2:]), g, price, d]
        if cur["s"] or cur["sp"] or cur["r"] or cur["rp"]:
            cur["avg"] = round(total / n) if n else None
            cur["top"] = top
            out[code] = cur
        for kind in ("sale", "rent"):
            seen = set()
            for price, key, g, d in sorted(recent[kind], reverse=True):
                if (key, g) in seen:
                    continue                     # 같은 단지·평형은 가장 비싼 1건만
                seen.add((key, g))
                parts = key.split("|")
                row = [code, parts[0], "|".join(parts[2:]), g, price, d]
                if kind == "sale":
                    pk = peak_trough(peaks.get((key, g), []))["peak"]
                    row.append(pk[1] if pk else None)      # 전고점(월평균) — 2021~2022 거래가 없으면 null
                deals[kind].append(row)
                if len(seen) >= 5:
                    break
    write_json(os.path.join(DATA, "summary.json"), {"asOf": today.isoformat(), "days": 30, "regions": out, "deals": deals}, by_line=False)


# ───────────────────────── 실행 ─────────────────────────
def run():
    now = dt.datetime.now(KST)
    today = now.date()
    cur = today.year * 100 + today.month
    t0 = time.time()
    regions = load_regions()
    write_json(os.path.join(DATA, "regions.json"), [[r["code"], r["sido"], r["sgg"], r["tier"]] for r in regions])

    spath = os.path.join(DATA, "state.json")
    state = read_json(spath, {})
    state.setdefault("ptr", {})
    state["ptr"].setdefault("sale", {})
    state["ptr"].setdefault("rent", {})

    daily = state.get("daily") or {}
    if daily.get("date") != today.isoformat():
        daily = {"date": today.isoformat(), "sale": 0, "rent": 0}
    used_before = {"sale": int(daily.get("sale", 0)), "rent": int(daily.get("rent", 0))}

    log = {"saved": 0, "failed": 0, "warnings": [], "stop": "", "cooldowns": 0, "gone": 0, "re": 0}
    try:
        api = Api(used_before)
    except KeyProblem as e:
        print("[중단]", e)
        return 1

    consecutive = 0
    restart = {"need": False}

    def save_state():
        state["daily"] = {"date": today.isoformat(),
                          "sale": DAILY_MAX_PER_API if "sale" in api.server_quota_hit else used_before["sale"] + api.calls["sale"],
                          "rent": DAILY_MAX_PER_API if "rent" in api.server_quota_hit else used_before["rent"] + api.calls["rent"]}
        write_json(spath, state)
        wolse_flush()

    blocked = set()  # 이번 실행에서 실패한 (종류, 지역) → 순서 유지를 위해 더 과거로 내려가지 않음

    def do(kind, code, ym, is_update, mode=""):
        """→ True 계속 / False 전체 중단.  mode 're' = 새 항목 다시 받기"""
        nonlocal consecutive
        if not api.available(kind) or (kind, code) in blocked:
            return True
        try:
            items = api.month(kind, code, ym)
        except QuotaExceeded:
            return api.available("sale") or api.available("rent")
        except KeyProblem as e:
            log["stop"] = "인증키 문제: %s" % e
            return False
        except TempError as e:
            log["failed"] += 1
            consecutive += 1
            blocked.add((kind, code))
            if len(log["warnings"]) < 50:
                log["warnings"].append("%s %s %d 실패: %s" % (kind, code, ym, e))
            if consecutive >= MAX_CONSECUTIVE_FAIL:
                log["cooldowns"] += 1
                if log["cooldowns"] > MAX_COOLDOWNS:
                    log["stop"] = "연속 실패가 계속됨(%d번 쉬어도 회복 안 됨) → API 장애로 판단, 다음 실행 때 이어서 진행" % MAX_COOLDOWNS
                    return False
                print("  … 연속 %d회 실패 → %d초 쉬고 다시 시도 (%d/%d)" % (consecutive, COOLDOWN_SEC, log["cooldowns"], MAX_COOLDOWNS))
                time.sleep(COOLDOWN_SEC)
                consecutive = 0
                restart["need"] = True   # 순서를 지키기 위해 과거수집을 처음부터 다시 훑음
            return True
        consecutive = 0
        if save_month(kind, code, ym, items, log["warnings"], is_update, log):
            log["saved"] += 1
        if not is_update:
            state["ptr"][kind][code] = ym
        if mode == "re":
            state.setdefault("re", {}).setdefault(kind, {})[code] = ym
            log["re"] += 1
        return True

    def time_left():
        if time.time() - t0 > MAX_MINUTES * 60:
            log["stop"] = log["stop"] or "실행 시간 한도(%d분) 도달" % MAX_MINUTES
            return False
        return True

    ok = True
    # 1) 최근 달 갱신 (하루 1번)
    if state.get("lastUpdate") != today.isoformat():
        done_all = True
        for kind, code, ym in update_tasks(regions, state, today, cur) + deep_tasks(regions, state, today, cur):
            if not time_left() or not (ok := do(kind, code, ym, True)):
                done_all = False
                break
            if not api.available(kind):
                done_all = False
        if done_all:
            state["lastUpdate"] = today.isoformat()

    # 2) 과거수집 → 3) 새 항목 다시 받기 (남은 호출 수 안에서, 며칠에 나눠)
    for label, maker, is_update, mode in (("과거수집", backfill_tasks, False, ""), ("새 항목 다시 받기", recollect_tasks, True, "re")):
        n = 0
        go = ok and (api.available("sale") or api.available("rent")) and not log["stop"]
        while go:
            restart["need"] = False
            blocked.clear()
            for kind, code, ym in maker(regions, state, cur):
                if not (api.available("sale") or api.available("rent")):
                    go = False
                    break
                if not time_left() or not do(kind, code, ym, is_update, mode):
                    go = False
                    break
                if restart["need"]:
                    break
                n += 1
                if n % 200 == 0:
                    save_state()  # 중간 저장
                    print("  … %s %d건 진행 (호출: 매매 %d, 전세 %d / 실패 %d)" % (label, n, api.calls["sale"], api.calls["rent"], log["failed"]))
            else:
                go = False       # 끝까지 다 돌았음 (남은 일 없음)

    save_state()

    # 4) 대시보드용 상태 파일
    progress = {}
    for kind in ("sale", "rent"):
        total = len(regions) * months_between(START_YM[kind], cur)
        done = sum(months_between(max(p, START_YM[kind]), cur) for c, p in state["ptr"][kind].items()
                   if any(r["code"] == c for r in regions))
        prio_total = len([r for r in regions if r["tier"] == 1]) * months_between(PRIORITY_FROM_YM, cur)
        prio_done = sum(months_between(max(state["ptr"][kind].get(r["code"], cur + 1), PRIORITY_FROM_YM), cur)
                        for r in regions if r["tier"] == 1 and state["ptr"][kind].get(r["code"]))
        progress[kind] = {"done": done, "total": total, "priorityDone": min(prio_done, prio_total), "priorityTotal": prio_total}
    re_prog = {}
    for kind in ("rent", "sale"):
        per = months_between(RE_FROM[kind], cur)
        dn = state.get("re", {}).get(kind, {})
        re_prog[kind] = {"from": RE_FROM[kind], "done": sum(min(per, months_between(max(p, RE_FROM[kind]), cur)) for p in dn.values()), "total": per * len(regions)}
    empty = []
    QUIET = {"28720"}   # 원래 아파트 거래가 거의 없는 지역(인천 옹진군 섬 지역) → '지역코드 변경 의심' 경고에서 뺌
    for r in regions:
        p = state["ptr"]["sale"].get(r["code"])
        if r["code"] not in QUIET and p and months_between(p, cur) >= 12 and not read_json(os.path.join(DATA, "index", r["code"] + ".json"), {}).get("c"):
            empty.append("%s %s(%s)" % (r["sido"], r["sgg"], r["code"]))
    write_json(os.path.join(DATA, "status.json"), {
        "updatedAt": dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        "lastUpdate": state.get("lastUpdate", ""),
        "progress": progress,
        "recollect": re_prog,           # 새 항목(전세 신규·갱신, 매매 동·등기·법인) 다시 받기 진행
        "lateCancel": log["gone"],      # 이번 실행에서 지워진(그 사이 취소된) 매매 건수
        "lastRun": {"calls": api.calls, "savedMonths": log["saved"], "failed": log["failed"], "recollected": log["re"],
                    "stop": log["stop"], "closed": api.closed, "months": api.months, "cooldowns": log["cooldowns"], "minutes": round((time.time() - t0) / 60),
                    "usedToday": state.get("daily"), "warnings": log["warnings"][:50]},
        "emptyRegions": empty,  # 1년치 이상 받았는데 단지가 0개 → 지역코드 변경 의심
    })
    build_summary(regions, today)
    try:
        print("[단지 이름 목록] %d개 단지" % build_names(regions))
    except Exception as e:
        print("[단지 이름 목록] 건너뜀: %s: %s" % (type(e).__name__, e))
    # 시장 신호(신고가·급락·히트맵·온도 점수용)와 추가 자료(단지 세대수, R-ONE 통계). 여기서 오류가 나도 실거래 수집 결과는 그대로 둠
    try:
        import signals
        print("[시장 신호] %d개 지역 계산" % signals.build(regions, today, state, DATA))
    except Exception as e:
        print("[시장 신호] 건너뜀: %s: %s" % (type(e).__name__, e))
    if os.environ.get("SKIP_EXTRA") != "1":
        try:
            import extra
            extra.ROOT, extra.DATA = ROOT, DATA
            extra.run(regions)
        except Exception as e:
            print("[추가 자료] 건너뜀: %s: %s" % (type(e).__name__, e))
    for k, label in (("sale", "매매"), ("rent", "전세")):
        if api.months[k]:
            print("  - %s: %d달을 받는 데 %d번 호출 (한 달 평균 %.1f번)" % (label, api.months[k], api.calls[k], api.calls[k] / api.months[k]))
    print("[완료] 저장 %d달, 실패 %d건, 호출 매매 %d / 전세 %d, %d분 소요 (오늘 누적 호출: 매매 %d / 전세 %d)" % (
        log["saved"], log["failed"], api.calls["sale"], api.calls["rent"], round((time.time() - t0) / 60), state["daily"]["sale"], state["daily"]["rent"]))
    for k, v in api.closed.items():
        print("  -", k, ":", v)
    if log["stop"]:
        print("  - 중단 사유:", log["stop"])
    for w in log["warnings"][:20]:
        print("  ! " + w)
    # 인증키 문제만 '실패'로 표시 (메일 알림). 그 외에는 다음 실행 때 자동으로 이어서 진행.
    return 1 if log["stop"].startswith("인증키") else 0


def check():
    """인증키 시험: 서울 종로구 지난달 조회. 한도 초과는 오류가 아님(다음 단계에서 알아서 쉼)"""
    today = dt.datetime.now(KST).date()
    ym = ym_add(today.year * 100 + today.month, -1)
    try:
        api = Api()
    except KeyProblem as e:
        print("[오류]", e)
        return 1
    worst = 0
    for kind, label in (("sale", "매매"), ("rent", "전월세")):
        try:
            items, total = api._one(kind, "11110", ym, 1)
            print("[정상] %s API: 종로구 %d → %d건" % (label, ym, total))
        except QuotaExceeded as e:
            print("[한도] %s API: 오늘 호출 한도를 다 썼습니다. 한도가 다시 채워지면(보통 자정) 자동으로 이어받습니다. (%s)" % (label, e))
        except Exception as e:
            print("[오류] %s API: %s: %s" % (label, type(e).__name__, e))
            worst = 1
    return worst

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(line_buffering=True)   # 진행 상황이 Actions 화면에 바로 보이게
    except Exception:
        pass
    sys.exit(check() if "--check" in sys.argv else run())
