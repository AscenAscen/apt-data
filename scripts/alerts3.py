#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
주간 요약 · 목표가 · 만기 알림 → 텔레그램 (알림 탭 [🎯 목표가·요약], 2026.12.24)
=================================================
GitHub Actions(.github/workflows/alerts.yml)의 세 번째 단계로, 실거래 자동 수집이 끝날 때마다 실행됩니다.
네 가지 모두 알림 탭에서 따로 켜고 끕니다. 하나도 안 켰으면 아무것도 보내지 않습니다.

  1) 주간 요약   정한 요일 아침에 한 번 — 내 단지에 한 주 동안 새로 신고된 거래, 관심 지역 흐름(같은 단지끼리 전월 대비 · 부동산원 주간 지수), 다가오는 만기
  2) 목표가      정해 둔 값 이하(또는 이상)의 새 실거래가 신고되면 바로
  3) 세입자 만기 보유 단지 장부에 적은 만기 6개월 · 2개월 반 · 1개월 전에
  4) 인증키 만료 적어 둔 만료일 30일 · 7일 · 1일 전, 지난 뒤 한 번

읽는 곳  Firestore  users/{계정}/autosync/alerts3
   { v, weekly:{on,dow(1=월…7=일),hour}, target:{on,items:[{id,code,key,g,name,sgg,dong,k:'sale'|'rent',op:'le'|'ge',p(만원)}]},
     hold:{on,items:[{id,name,g,end:'YYYY-MM-DD'}]}, keys:{on,items:[{n,d:'YYYY-MM-DD'}]}, watch:[{id,code,key,g,name,sgg,dong}], regs:[지역코드…] }
남기는 곳  users/{계정}/autosync/alert3state  { json: 기록, pub: 화면에 보여 줄 요약 }

안전장치는 alerts.py 와 같음 — 같은 것을 두 번 보내지 않음 · 보내기에 실패하면 기록을 남기지 않아 다음에 다시 · 비밀 값은 로그에 찍지 않음
매수가·전세금 같은 장부의 금액은 이 문서에 담지 않습니다 (만기일과 단지 이름만).

사용:  python scripts/alerts3.py [--dry-run] [--weekly(요일이 아니어도 주간 요약 보내 보기)]
"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alerts as A
import alerts2 as A2

HOLD_STAGES = [(180, "6개월"), (75, "두 달 반"), (30, "한 달")]
KEY_STAGES = [30, 7, 1]
MAX_WEEK_LINES = 14
WD = "월화수목금토일"


def _json(name):
    try:
        with open(os.path.join(A.DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _date(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def label(it):
    g = it.get("g")
    return f"{it.get('name', '')}{'' if g in (None, '') else f' {g}㎡'}"


# ───────────────────────── 2) 목표가 ─────────────────────────
def targets(doc, state, today):
    """→ (보낼 글자 줄, 확정할 기록 함수)"""
    t = state.setdefault("tg", {})
    lines, commits, keep, hits = [], [], set(), 0
    for it in (doc.get("target") or {}).get("items") or []:
        try:
            p = int(round(float(it["p"])))
        except (KeyError, TypeError, ValueError):
            continue
        kind, op = it.get("k") or "sale", it.get("op") or "le"
        if p <= 0 or kind not in ("sale", "rent") or not it.get("code") or not it.get("key"):
            continue
        sid = f"{it['code']}|{it['key']}#{it.get('g', '')}|{kind}|{op}|{p}"
        if sid in keep:
            continue
        keep.add(sid)
        cur = {k: e for k, e in A2.recent_for(kind, it, today).items() if (e["price"] <= p if op == "le" else e["price"] >= p)}
        if sid not in t:                                   # 처음 보는 목표 → 이미 있던 거래는 알리지 않고 기준만 잡음
            commits.append((sid, sorted(cur)))
            continue
        new = [(k, e) for k, e in cur.items() if k not in t[sid]]
        commits.append((sid, sorted(set(t[sid]) | set(cur))))
        if not new:
            continue
        hits += len(new)
        lines.append(f"🏢 {label(it)} ({it.get('sgg', '')} {it.get('dong', '')}) — 목표 {A.KIND_NAME[kind]} {A.won(p)} {'이하' if op == 'le' else '이상'}")
        for k, e in sorted(new, key=lambda x: x[1]["date"], reverse=True)[:6]:
            d = int(e["price"]) - p
            lines.append(f"  {A.trade_line(kind, e)}" + (f" (목표보다 {A.won(abs(d))} {'낮음' if d < 0 else '높음'})" if d else ""))
    low = f"{today - dt.timedelta(days=A.WINDOW_DAYS + 2):%Y%m%d}"

    def commit():
        for sid, ks in commits:
            t[sid] = [k for k in ks if k[:8] >= low]
        for sid in [s for s in t if s not in keep]:
            del t[sid]
    return (["🎯 목표가에 닿은 새 실거래"] + lines if lines else []), commit, hits


# ───────────────────────── 3) 만기 · 4) 키 ─────────────────────────
def holds(doc, state, today):
    done = state.setdefault("hold", {})
    lines, marks, keep = [], [], set()
    for it in (doc.get("hold") or {}).get("items") or []:
        end = _date(it.get("end"))
        if not end:
            continue
        left = (end - today).days
        base = f"{it.get('id', '')}|{end}"
        keep.add(base)
        if left < 0:
            continue
        stage = next((s for s in sorted(HOLD_STAGES) if left <= s[0]), None)
        if not stage or f"{base}|{stage[0]}" in done:
            continue
        lines.append(f"🏠 {label(it)} — 세입자 만기 {end.year}.{end.month}.{end.day} ({left}일 남음, {stage[1]} 전)")
        marks.append(f"{base}|{stage[0]}")
    if lines:
        lines = ["📅 보유 단지 만기 알림"] + lines + ["", "계약갱신요구는 만기 6개월 전부터 2개월 전까지예요. 올릴지·새로 받을지 미리 정해 두세요."]

    def commit():
        for m in marks:
            done[m] = today.isoformat()
        for k in [k for k in done if k.rsplit("|", 1)[0] not in keep]:
            del done[k]
    return lines, commit


def keys(doc, state, today):
    done = state.setdefault("keys", {})
    lines, marks, keep = [], [], set()
    for it in (doc.get("keys") or {}).get("items") or []:
        d = _date(it.get("d"))
        if not d or not it.get("n"):
            continue
        left = (d - today).days
        base = f"{it['n']}|{d}"
        keep.add(base)
        stage = "end" if left <= 0 else next((str(x) for x in sorted(KEY_STAGES) if left <= x), None)
        if not stage or f"{base}|{stage}" in done:
            continue
        lines.append(f"· {it['n']} — {d} ({'만료됨' if left <= 0 else f'{left}일 남음'})")
        marks.append(f"{base}|{stage}")
    if lines:
        lines = ["🔑 인증키 만료 알림"] + lines + ["", "만료되면 그 자료의 수집이 멈춰요. 각 사이트에서 연장한 뒤 알림 탭의 만료일을 새 날짜로 고쳐 주세요."]

    def commit():
        for m in marks:
            done[m] = today.isoformat()
        for k in [k for k in done if k.rsplit("|", 1)[0] not in keep]:
            del done[k]
    return lines, commit


# ───────────────────────── 1) 주간 요약 ─────────────────────────
def week_due(doc, state, now, force=False):
    w = doc.get("weekly") or {}
    if force:
        return True
    if not w.get("on"):
        return False
    dow, hour = int(w.get("dow") or 1), int(w.get("hour") if w.get("hour") is not None else 8)
    passed = now.isoweekday() - dow
    if passed < 0 or passed > 2 or (passed == 0 and now.hour < hour):     # 그날 못 돌았으면 이틀 뒤까지는 늦게라도 보냄
        return False
    return state.get("wk") != "%d-%02d" % now.isocalendar()[:2]


def pct(a, b):
    return (a / b - 1) * 100 if a and b else None


def week_text(doc, state, today):
    snap = state.setdefault("snap", {})
    items, seen = [], set()
    for it in doc.get("watch") or []:
        iid = it.get("id") or f"{it.get('code')}|{it.get('key')}#{it.get('g', '')}"
        if it.get("code") and it.get("key") and iid not in seen:
            seen.add(iid); items.append((iid, it))
    first = not snap
    news, count, cur_all = [], {"sale": 0, "rent": 0}, {}
    for iid, it in items:
        for kind in ("sale", "rent"):
            sid = f"{iid}|{kind}"
            cur = A2.recent_for(kind, it, today)
            cur_all[sid] = sorted(cur)
            if sid not in snap:
                continue
            old = set(snap[sid])
            for k, e in cur.items():
                if k in old:
                    continue
                count[kind] += e["n"]
                prev = sorted((d, p) for d, p in A2.history(kind, it["code"], it["key"], it.get("g"), today) if d < e["date"])
                ch = pct(e["price"], prev[-1][1]) if prev and not str(e["area"]).endswith("d") else None
                news.append((kind, it, e, ch, kind == "sale" and A2.is_record(kind, it, e, today)))
    out = [f"🗓 주간 요약 ({today.month}/{today.day} {WD[today.weekday()]})"]
    if items:
        out += ["", f"■ 내 단지 {len(items)}곳 — 한 주 동안 새로 신고된 거래: 매매 {count['sale']}건 · 전세 {count['rent']}건" if not first else f"■ 내 단지 {len(items)}곳을 기억했어요. 다음 주부터 한 주 동안 새로 신고된 거래를 모아 드려요."]
        news.sort(key=lambda x: (x[0] != "sale", not x[4], -(abs(x[3]) if x[3] is not None else 0)))
        for kind, it, e, ch, rec in news[:MAX_WEEK_LINES]:
            out.append(f"· {label(it)} {A.KIND_NAME[kind]} {A.won(e['price'])} {e['floor']}층 {e['date'].month}/{e['date'].day}" + (f" (직전 {ch:+.1f}%)" if ch is not None else "") + (" 🔴신고가" if rec else ""))
        if len(news) > MAX_WEEK_LINES:
            out.append(f"  … 외 {len(news) - MAX_WEEK_LINES}건 (시세트래킹에서 확인)")
    regs = [str(c) for c in doc.get("regs") or []][:12]
    if regs:
        ms = (_json("monthly_summary.json") or {}).get("months") or {}
        done = [m for m in sorted(ms, reverse=True) if int(m) < today.year * 100 + today.month]
        rows = []
        for c in regs:
            r = ((ms.get(done[0]) or {}).get("regions") or {}).get(c) if done else None
            if not r:
                continue
            t = []
            for k, nm in (("84", "84㎡"), ("59", "59㎡")):
                if r.get("m" + k) is not None and (r.get("m" + k + "n") or 0) >= 5:
                    t.append(f"{nm} {r['m' + k]:+.1f}%")
            rows.append(f"· {r['name'].split(' ', 1)[-1]} 매매 {r.get('n', 0)}건" + (" · 같은 단지끼리 전월 대비 " + " / ".join(t) if t else ""))
        if rows:
            out += ["", f"■ 관심 지역 {int(done[0]) % 100}월 (신고 거의 끝난 달)"] + rows
        wk = week_index(regs)
        if wk:
            out += ["", f"■ 부동산원 주간 매매지수 ({wk[0]})"] + wk[1]
    mc = _json("macro.json") or {}
    rt = mc.get("rate") or {}
    parts = [f"{nm} {rt[k][-1][1]:g}% ({rt[k][-1][0] % 100}월)" for k, nm in (("base", "기준금리"), ("mort", "주택담보대출")) if rt.get(k)]
    if parts:
        out += ["", "■ 금리  " + " · ".join(parts)]
    soon = sorted((e, it) for it in (doc.get("hold") or {}).get("items") or [] for e in [_date(it.get("end"))] if e and 0 <= (e - today).days <= 200) if (doc.get("hold") or {}).get("on") else []
    if soon:
        out += ["", "■ 다가오는 세입자 만기"] + [f"· {label(it)} {e.year}.{e.month}.{e.day} ({(e - today).days}일 남음)" for e, it in soon[:6]]

    def commit(now):
        state["wk"] = "%d-%02d" % now.isocalendar()[:2]
        state["snap"] = cur_all
    return out, commit


def week_index(regs):
    """관심 지역의 부동산원 주간 매매지수 변화 (이번 주, 앞 주)"""
    j, reg = _json("rone_week.json"), {str(r[0]): r for r in _json("regions.json") or []}
    if not j or not j.get("sale") or len(j.get("weeks") or []) < 3:
        return None
    out = []
    norm = lambda s: "".join(ch for ch in str(s) if ch.isalnum())
    for c in regs:
        r = reg.get(c)
        if not r:
            continue
        sd = norm(r[1])[:2]
        sd = {"전라": "전", "경상": "경", "충청": "충"}.get(sd, sd)
        cand = sorted((n for n in j["sale"] if norm(n).endswith(norm(r[2])) and norm(n).startswith(sd)), key=len)
        v = j["sale"].get(cand[0]) if cand else None
        if not v or v[-1] is None or v[-2] is None:
            continue
        a, b = pct(v[-1], v[-2]), pct(v[-2], v[-3])
        out.append(f"· {r[2]} {a:+.2f}%" + (f" (앞 주 {b:+.2f}%)" if b is not None else ""))
    w = str(j["weeks"][-1])
    return (f"{int(w[4:6])}/{int(w[6:8])} 주", out) if out else None


# ───────────────────────── 실행 ─────────────────────────
def process(doc, state, now, send, force_week=False):
    today = now.date()
    log = state.setdefault("log", [])
    stamp = now.strftime("%m-%d %H:%M")
    sent = failed = 0

    def deliver(lines, commit, text):
        nonlocal sent, failed
        if not lines:
            commit(); return
        if send("\n".join(lines)):
            sent += 1; commit(); log.append({"at": stamp, "text": text})
        else:
            failed += 1
    if (doc.get("target") or {}).get("on"):
        l, c, n = targets(doc, state, today); deliver(l, c, f"목표가에 닿은 거래 {n}건")
    if (doc.get("hold") or {}).get("on"):
        l, c = holds(doc, state, today); deliver(l, c, "보유 단지 만기 알림")
    if (doc.get("keys") or {}).get("on"):
        l, c = keys(doc, state, today); deliver(l, c, "인증키 만료 알림")
    if week_due(doc, state, now, force_week):
        l, c = week_text(doc, state, today); deliver(l, lambda: c(now), "주간 요약" + (" (시험)" if force_week else ""))
        if not failed:
            state["wkAt"] = now.strftime("%Y-%m-%d %H:%M")
    del log[:-A.MAX_LOG]
    return state, sent, failed


def main():
    dry, force = "--dry-run" in sys.argv, "--weekly" in sys.argv or os.environ.get("A3_TEST", "").strip().lower() in ("true", "1", "yes")
    token2 = os.environ.get("TELEGRAM_BOT_TOKEN2", "").strip()
    token = token2 or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = (os.environ.get("TELEGRAM_CHAT_ID2", "").strip() if token2 else "") or os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    sa = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not dry and (not token or not chat):
        print("텔레그램 토큰/chat ID 가 비어 있습니다."); return 1
    if not sa:
        print("FIREBASE_SERVICE_ACCOUNT 가 비어 있습니다."); return 1
    try:
        fs = A.Fs(json.loads(sa))
    except Exception as e:  # noqa: BLE001
        print(f"FIREBASE_SERVICE_ACCOUNT 를 읽지 못했습니다 ({type(e).__name__})."); return 1
    owner = os.environ.get("OWNER_UID", "").strip()              # 주인 계정만 (다른 사람이 설정을 만들어도 내 텔레그램으로 오지 않게) — 비어 있으면 보내지 않음
    if not owner:
        print("OWNER_UID 가 비어 있어 건너뜁니다. (apt-data Secrets 에 주인 계정 번호를 넣어 주세요)"); return 0
    now = dt.datetime.now(A.KST)
    try:
        doc = fs.get(owner, "alerts3", "json")
    except Exception as e:  # noqa: BLE001
        print(f"Firestore 에 접속하지 못했습니다 ({type(e).__name__})."); return 1
    if not doc:
        print("목표가·요약 알림을 켜지 않았습니다. (대시보드 [알림 → 🎯 목표가·요약])"); return 0
    state = fs.get(owner, "alert3state", "json") or {}
    state, sent, failed = process(doc, state, now, A.make_sender(token, chat, dry), force)
    on = [n for k, n in (("weekly", "주간 요약"), ("target", "목표가"), ("hold", "만기"), ("keys", "키 만료")) if (doc.get(k) or {}).get("on")]
    print(f"켜 둔 것: {', '.join(on) or '없음'} · 보낸 메시지 {sent}건 · 실패 {failed}건")
    if dry:
        return 0
    pub = {"v": 1, "lastRun": now.strftime("%Y-%m-%d %H:%M"), "tg": "ok" if not failed else "fail", "wkAt": state.get("wkAt", ""), "log": state.get("log", [])[-30:], "bot": "2" if token2 else "1"}
    fs.put(owner, "alert3state", {"json": json.dumps(state, ensure_ascii=False, separators=(",", ":")), "pub": json.dumps(pub, ensure_ascii=False, separators=(",", ":"))})
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
