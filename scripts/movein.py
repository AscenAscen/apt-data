#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
입주 예정 물량 (전체 세대) — 한국부동산원 · 부동산R114 「공동주택 입주예정물량정보」 → data/movein.json

  지금 공급 탭의 세대수는 청약홈 '일반분양' 기준이라, 재개발·재건축처럼 조합원 몫이 큰 단지나 임대 단지가 빠져 실제 입주보다 적게 보입니다.
  이 자료는 30세대 이상 공동주택의 '전체 세대수'를 단지마다 알려 줍니다 (앞으로 약 2년 치, 반년~분기마다 새 판).

받는 방법 (둘 중 되는 것)
  1) 공공데이터포털에서 자동으로 — 파일데이터 15111714 의 [오픈API] 활용신청이 되어 있으면 가장 새 판을 찾아 받습니다. 키는 실거래와 같은 MOLIT_API_KEY
       신청: https://www.data.go.kr/data/15111714/fileData.do → [오픈API] 칸의 활용신청 (바로 승인)
  2) movein 폴더에 직접 올린 CSV·엑셀 — 위 신청이 어려우면 같은 곳에서 파일을 받아 이 저장소의 movein 폴더에 올리면 됩니다

  판이 바뀌면 새 판이 담은 달은 새 판으로 바꾸고, 그보다 앞선 달은 예전 판의 값을 그대로 남깁니다 (지난 입주 물량이 쌓임).

결과  data/movein.json   { asOf, base: 판 이름, from, to, items: [{ c, sd, sg, dg, nm, mv, hh, ty, r(임대 1), reb(정비사업 1), ad }] }
      data/movein_status.json  { asOf, ok, base, rows, unmatched, errors, needApply }
사용:  python scripts/movein.py            (보통)
       python scripts/movein.py --all      (예전 판까지 모두 다시)
"""
import csv, datetime as dt, glob, io, json, os, re, sys, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import supply as S

ROOT, DATA = S.ROOT, S.DATA
OUT, STATUS = os.path.join(DATA, "movein.json"), os.path.join(DATA, "movein_status.json")
SRC = os.path.join(ROOT, "movein")
PID = "15111714"
DOC = "https://infuser.odcloud.kr/oas/docs?namespace=%s/v1" % PID
BASE = "https://api.odcloud.kr/api/%s/v1" % PID
APPLY = "https://www.data.go.kr/data/%s/fileData.do" % PID
KST = dt.timezone(dt.timedelta(hours=9))
SIDO_FULL = {v: k for k, v in S.SIDO_SHORT.items()}


def editions():
    """판 목록 → [(기준일 yyyymmdd, 이름, uddi)] 오래된 것부터"""
    js = json.loads(S.http_get(DOC))
    out = []
    for path, v in (js.get("paths") or {}).items():
        m = re.search(r"(uddi:[0-9a-zA-Z\-_]+)", path)
        name = str(((v or {}).get("get") or {}).get("summary") or "")
        d = re.findall(r"(20\d{2})[.\-_]?(\d{2})[.\-_]?(\d{2})?", name)
        if m:
            out.append(("%s%s%s" % (d[-1][0], d[-1][1], d[-1][2] or "01") if d else "00000000", name, m.group(1)))
    return sorted(out)


def rows_of_file(path):
    """직접 올린 CSV·엑셀 → [{칸: 값}]"""
    if path.lower().endswith(".csv"):
        raw = open(path, "rb").read()
        for enc in ("utf-8-sig", "cp949"):
            try:
                txt = raw.decode(enc); break
            except UnicodeDecodeError:
                txt = raw.decode("cp949", "replace")
        return list(csv.DictReader(io.StringIO(txt)))
    import openpyxl
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]; ws.reset_dimensions()
    head, out = None, []
    for r in ws.iter_rows(values_only=True):
        c = ["" if x is None else str(x).strip() for x in r]
        if head is None:
            if any("세대" in x for x in c) and any("입주" in x for x in c): head = c
            continue
        out.append(dict(zip(head, c)))
    return out


def pick(row, *words):
    """칸 이름이 조금 달라도 찾기 (입주예정월 / 입주예정년월 / 입주 예정월 …)"""
    for w in words:
        for k in row:
            if w in re.sub(r"\s", "", str(k)): return row[k]
    return None


def to_items(rows, match, unmatched):
    items = []
    for r in rows:
        mv = S.ym(pick(r, "입주예정월", "입주예정년월", "입주예정", "입주월", "입주년월"))
        hh = int(S.num(pick(r, "세대수", "총세대", "세대")) or 0)
        nm = str(pick(r, "아파트명", "단지명", "주택명", "사업명") or "").strip()
        if not mv or not hh or not (200001 <= mv <= 209912): continue
        ty = str(pick(r, "사업유형", "유형", "구분") or "").strip()
        ad = re.sub(r"\s+", " ", str(pick(r, "주소", "소재지", "위치") or "")).strip()
        area = str(pick(r, "지역", "시도") or "").strip()
        first = ad.split()[0] if ad.split() else ""
        if area and not re.search(r"(특별시|광역시|자치시|자치도|도)$", first) and first[:2] != area[:2]:
            ad = "%s %s" % (SIDO_FULL.get(area, area), ad)               # 주소에 시도가 빠져 있으면 지역 칸을 붙임
        reg, dong = match(ad)
        if reg is None: unmatched.append(ad)
        items.append({"c": reg[0] if reg else "", "sd": reg[1] if reg else "", "sg": reg[2] if reg else "", "dg": dong, "nm": nm, "mv": mv, "hh": hh, "ty": ty,
                      "r": 1 if "임대" in ty else 0, "reb": 1 if re.search(r"재건축|재개발|정비|조합", ty) and "지역주택" not in ty else 0, "ad": ad})
    return items


def merge(old, new):
    """새 판이 담은 달부터는 새 판, 그보다 앞선 달은 예전 값"""
    if not new: return old
    lo = min(x["mv"] for x in new)
    return [x for x in old if x["mv"] < lo] + new


def main():
    now = dt.datetime.now(KST)
    st = {"asOf": now.strftime("%Y-%m-%d %H:%M"), "ok": False, "errors": [], "notes": [], "apply": APPLY}
    prev = {}
    try: prev = json.load(open(OUT, encoding="utf-8"))
    except Exception: pass
    old_st = {}
    try: old_st = json.load(open(STATUS, encoding="utf-8"))
    except Exception: pass
    done = set() if "--all" in sys.argv else set(old_st.get("editions") or [])
    items = [] if "--all" in sys.argv else (prev.get("items") or [])
    match, unmatched, base, got = S.build_matcher(), [], prev.get("base") or "", 0
    # 1) 공공데이터포털
    try:
        eds = editions()
        api = S.Api(S.service_key())
        todo = [e for e in eds if e[2] not in done]
        for d, name, ud in todo:
            rows = api.all(BASE, ud)
            if rows and not st.get("fields"): st["fields"] = sorted(rows[0].keys())
            new = to_items(rows, match, unmatched)
            if new: items = merge(items, new); base = name or d; got += len(new)
            done.add(ud)
        st["editions"] = sorted(done & {e[2] for e in eds}); st["ok"] = True
        if not todo: st["notes"].append("새 판 없음 (가장 새 판: %s)" % (eds[-1][1] if eds else "-"))
    except S.KeyProblem as e:
        st["needApply"] = 1; st["editions"] = sorted(done)
        st["errors"].append("활용신청이 필요합니다 → %s 의 [오픈API] 활용신청 (%s)" % (APPLY, str(e)[:160]))
    except Exception as e:  # noqa: BLE001
        st["editions"] = sorted(done)
        st["errors"].append("%s: %s" % (type(e).__name__, str(e)[:200]))
        if "Unauthorized" in str(e) or "401" in str(e) or "403" in str(e): st["needApply"] = 1
    # 2) 직접 올린 파일 (자동으로 못 받았을 때)
    st["files"] = sorted(old_st.get("files") or [])
    if not got and not st["ok"]:
        files = sorted(glob.glob(os.path.join(SRC, "*.csv")) + glob.glob(os.path.join(SRC, "*.xlsx")))
        seen = set(old_st.get("files") or []) if "--all" not in sys.argv else set()
        for f in files:
            nm = os.path.basename(f)
            if nm in seen: continue
            try: new = to_items(rows_of_file(f), match, unmatched)
            except Exception as e:  # noqa: BLE001
                st["errors"].append("%s: %s" % (nm, str(e)[:120])); continue
            if new: items = merge(items, new); base = nm; got += len(new); st["ok"] = True
            seen.add(nm)
        st["files"] = sorted(seen)
    items.sort(key=lambda x: (x["mv"], x["c"], -x["hh"], x["nm"]))
    st.update({"base": base, "rows": len(items), "new": got, "unmatched": len(unmatched), "sample": unmatched[:8]})
    if items and got:
        out = {"asOf": now.strftime("%Y-%m-%d"), "base": base, "from": items[0]["mv"], "to": items[-1]["mv"], "items": items}
        with open(OUT, "w", encoding="utf-8") as f:
            f.write(json.dumps({k: v for k, v in out.items() if k != "items"}, ensure_ascii=False)[:-1] + ',"items":[\n')
            f.write(",\n".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in items)); f.write("\n]}\n")
    with open(STATUS, "w", encoding="utf-8") as f: json.dump(st, f, ensure_ascii=False, indent=1)
    print("[입주 물량] %s · 단지 %d곳 (새로 %d) · 지역 못 찾음 %d%s" % (base or "자료 없음", len(items), got, len(unmatched), " · " + " / ".join(st["errors"]) if st["errors"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
