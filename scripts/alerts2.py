#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
트래킹 단지 새 실거래 → 텔레그램 알림 (알림 탭 [📈 트래킹 단지], 메뉴 개편 4단계 2026.12)
=================================================
GitHub Actions(.github/workflows/alerts.yml)의 두 번째 단계로, 실거래 자동 수집이 끝날 때마다 실행됩니다.
[🏠 보유 단지] 알림(scripts/alerts.py)과 따로 돌고, 기록도 따로 남깁니다.

하는 일
  1) Firestore  users/{계정}/autosync/alerts2  에서 감시 목록을 읽음 (대시보드가 시세트래킹의 고른 폴더로 만들어 저장)
       {on, kinds:{sale,rent}, folders:[…], items:[{id, code, key, g(평형=전용㎡ 정수), name, sgg, dong, f(폴더), ask:{s,sm,r,rm}}]}
  2) 단지마다 그 평형(g)의 최근 거래(계약일 120일 안)만 보고, 지난번에 없던 거래를 찾음
  3) 새 거래를 한 번에 묶어 폴더별로 정리해 텔레그램으로 보냄
       · 내가 적은 최근 호가와 비교 (매매 ↔ 매매 호가, 전세 ↔ 전세 호가)
       · 그 평형의 이전 최고가(직거래 빼고, 2006년~)보다 비싸면 🔴 신고가
  4) [🏠 보유 단지] 알림 목록에 있는 단지는 빼고 봄 (같은 거래를 두 번 받지 않게)
  5) 결과를 users/{계정}/autosync/alert2state 에 남김 (대시보드가 읽어서 보여 줌)

텔레그램 봇
  TELEGRAM_BOT_TOKEN2 (+ TELEGRAM_CHAT_ID2) 가 있으면 그 봇으로, 없으면 기존 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 로 보냅니다.
  비밀 값(토큰·키)은 로그에 찍지 않습니다. 호가는 내 계정 문서와 내 텔레그램으로만 갑니다.

안전장치는 alerts.py 와 같음: 같은 거래 두 번 안 알림 · 보내기 실패하면 기록을 안 바꿔서 다음에 다시 · 꺼 둔 동안 거래는 조용히 넘어감
처음 등록한 단지는 "등록 확인" 한 줄만 보내고 그다음 새 거래부터 알림

사용:  python scripts/alerts2.py            실제 발송
       python scripts/alerts2.py --dry-run  보내지 않고 화면에만 출력 (Firestore 에도 쓰지 않음)
"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alerts as A                     # 같은 폴더의 alerts.py (실거래 읽기·텔레그램·Firestore 를 그대로 씀)

FIRST_YEAR = 2006
MAX_LINES_PER_ITEM = 8
KIND_NAME = A.KIND_NAME


def g_of(area):
    try:
        return int(float(str(area).rstrip("d")))
    except ValueError:
        return None


def recent_for(kind, it, today):
    """그 평형(g)의 최근 거래만 (g 가 없으면 모든 평형)"""
    cur = A.recent_trades(kind, it["code"], it["key"], today)
    g = it.get("g")
    if g in (None, ""):
        return cur
    return {k: e for k, e in cur.items() if g_of(e["area"]) == int(g)}


_hist = {}


def history(kind, code, key, g, today):
    """[(날짜, 가격)] — 그 단지·평형의 모든 거래 (직거래 빼고, FIRST_YEAR~올해)"""
    hk = (kind, code, key, g)
    if hk in _hist:
        return _hist[hk]
    out = []
    for y in range(FIRST_YEAR, today.year + 1):
        areas = A.load_year(kind, code, y).get(key) or {}
        for area, arr in areas.items():
            if str(area).endswith("d"):
                continue
            if g not in (None, "") and g_of(area) != int(g):
                continue
            for i in range(0, len(arr) - 2, 3):
                md, price = arr[i], arr[i + 2]
                try:
                    out.append((dt.date(y, md // 100, md % 100), int(price)))
                except (ValueError, TypeError):
                    continue
    _hist[hk] = out
    return out


def is_record(kind, it, e, today):
    """이 거래가 그 평형의 이전 최고가보다 비싼가 (같은 날 이전 거래까지 포함해 비교, 직거래는 신고가 아님)"""
    if str(e["area"]).endswith("d"):
        return False
    prev = [p for d, p in history(kind, it["code"], it["key"], it.get("g"), today) if d < e["date"]]
    return bool(prev) and int(e["price"]) > max(prev)


def ask_text(kind, it, e):
    ask = it.get("ask") or {}
    v, m = (ask.get("s"), ask.get("sm")) if kind == "sale" else (ask.get("r"), ask.get("rm"))
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    diff = int(e["price"]) - v
    pct = diff / v * 100
    sign = "+" if diff > 0 else "−" if diff < 0 else "±"
    when = f"{str(m)[2:4]}.{str(m)[4:6]} " if m else ""
    return f"내 {when}호가 {A.won(v)} 대비 {sign}{A.won(abs(diff)) if diff else '0'} ({pct:+.1f}%)"


def line(kind, it, e, extra, today):
    d = e["date"]
    parts = [f"[{KIND_NAME[kind]}] {A.area_text(e['area'])} · {e['floor']}층 · {d.month}/{d.day} · {A.won(e['price'])}" + (f" ×{extra}건" if extra > 1 else "")]
    if is_record(kind, it, e, today):
        parts.append("🔴 신고가")
    a = ask_text(kind, it, e)
    if a:
        parts.append(a)
    return " · ".join(parts)


def process(doc, state, held, today, send, log_time):
    on = bool(doc.get("on", 1))
    kinds = [k for k in ("sale", "rent") if (doc.get("kinds") or {"sale": 1, "rent": 1}).get(k)]
    c = state.setdefault("c", {})
    log = state.setdefault("log", [])
    keep, seen, watched = set(), set(), []
    cutoff = (today - dt.timedelta(days=A.WINDOW_DAYS + 2)).strftime("%Y%m%d")
    folders = {}                         # 폴더 → [(머리줄, [거래줄])]
    commits, welcome, total = [], 0, 0
    fresh = {}                           # 처음 보는 단지의 기준 — "등록 확인"을 보낸 뒤에만 기록 (실패하면 다음에 다시 보냄)

    for it in doc.get("items", []):
        if not it.get("code") or not it.get("key"):
            continue
        if f"{it['code']}|{it['key']}" in held:            # ③ 보유 단지 알림에 있는 단지는 빼기
            continue
        iid = it.get("id") or f"{it['code']}|{it['key']}#{it.get('g', '')}"
        if iid in seen:
            continue
        seen.add(iid)
        watched.append(iid)
        lines = []
        for kind in kinds:
            sid = f"{iid}|{kind}"
            keep.add(sid)
            cur = recent_for(kind, it, today)
            st = c.get(sid)
            if st is None:                                 # 처음 보는 단지 → 기준만 잡음
                fresh[sid] = {"t": {k: e["n"] for k, e in cur.items()}}
                welcome += 1 if kind == kinds[0] else 0
                continue
            prev = st.get("t", {})
            new = [(e, e["n"] - prev.get(k, 0)) for k, e in cur.items() if e["n"] - prev.get(k, 0) > 0]
            commits.append((sid, cur))
            if not new:
                continue
            new.sort(key=lambda x: x[0]["date"], reverse=True)
            n = sum(x[1] for x in new)
            total += n
            for e, extra in new[:MAX_LINES_PER_ITEM]:
                lines.append(line(kind, it, e, extra, today))
            if len(new) > MAX_LINES_PER_ITEM:
                lines.append(f"… 외 {sum(x[1] for x in new[MAX_LINES_PER_ITEM:])}건")
        if lines:
            g = it.get("g")
            head = f"🏢 {it.get('name', '')} {'' if g in (None, '') else str(g) + '㎡'}  ({it.get('sgg', '')} {it.get('dong', '')})".replace("( ", "(").replace("  (", " (")
            folders.setdefault(it.get("f") or "기본", []).append((head, lines))

    sent = failed = 0
    ok = True
    if folders:
        parts = [f"📈 트래킹 단지 새 실거래 {total}건"]
        for f, blocks in folders.items():
            parts.append("")
            parts.append(f"📁 {f}")
            for head, lines in blocks:
                parts.append(head)
                parts += ["  " + x for x in lines]
        text = "\n".join(parts)
        if on:
            ok = send(text)
            if ok:
                sent += 1
                n_items = sum(len(b) for b in folders.values())
                log.append({"at": log_time, "text": f"{n_items}개 단지 · {total}건 (" + ", ".join(f"{f} {len(b)}" for f, b in folders.items()) + ")"})
            else:
                failed += 1
    if ok:                                                 # 보냈거나(또는 꺼 둔 상태) → 기록 맞춤. 실패하면 다음에 다시
        for sid, cur in commits:
            A.commit(c, sid, cur)

    if welcome:
        if not on or send(f"✅ 트래킹 단지 알림 등록 확인\n새로 감시를 시작한 단지 {welcome}곳 — 앞으로 새 실거래가 신고되면 묶어서 알려 드려요."):
            sent += 1 if on else 0
            c.update(fresh)                                # 보냈을 때만 기준을 남김
        else:
            failed += 1                                    # 못 보냈으면 기준을 안 남겨서 다음 실행 때 다시 "등록 확인"

    for sid in list(c.keys()):
        if sid not in keep:
            del c[sid]
            continue
        t = c[sid].get("t", {})
        for k in [k for k in t if k[:8] < cutoff]:
            del t[k]
    del log[:-A.MAX_LOG]
    state["w"] = watched
    return state, sent, failed


def main():
    dry = "--dry-run" in sys.argv
    token2 = os.environ.get("TELEGRAM_BOT_TOKEN2", "").strip()
    token = token2 or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = (os.environ.get("TELEGRAM_CHAT_ID2", "").strip() if token2 else "") or os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    sa = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not dry and (not token or not chat):
        print("텔레그램 토큰/chat ID 가 비어 있습니다. (TELEGRAM_BOT_TOKEN2 또는 TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)")
        return 1
    if not sa:
        print("FIREBASE_SERVICE_ACCOUNT 가 비어 있습니다.")
        return 1
    try:
        fs = A.Fs(json.loads(sa))
    except Exception as e:
        print(f"FIREBASE_SERVICE_ACCOUNT 를 읽지 못했습니다 ({type(e).__name__}).")
        return 1
    print("봇: " + ("별도 봇(TELEGRAM_BOT_TOKEN2)" if token2 else "기존 봇(TELEGRAM_BOT_TOKEN)"))

    now = dt.datetime.now(A.KST)
    today = now.date()
    stamp = now.strftime("%m-%d %H:%M")
    send = A.make_sender(token, chat, dry)
    try:
        uids = fs.uids()
    except Exception as e:
        print(f"Firestore 에 접속하지 못했습니다 ({type(e).__name__}).")
        return 1

    total_sent = total_fail = users = 0
    owner = os.environ.get("OWNER_UID", "").strip()          # 2026.12: 주인 계정만 알림 (다른 사용자가 알림 설정을 만들어도 내 텔레그램으로 안 감)
    if owner:
        uids = [u for u in uids if u == owner]
        print("주인 계정만 확인합니다 (OWNER_UID).")
    else:
        print("⚠️ OWNER_UID 가 비어 있어 모든 계정을 확인합니다. apt-data Secrets 에 OWNER_UID(주인 계정 번호)를 넣어 주세요.")
    for uid in uids:
        doc = fs.get(uid, "alerts2", "json")
        if not doc:
            continue
        users += 1
        h = fs.get(uid, "alerts", "json") or {}
        held = {f"{i['code']}|{i['key']}" for i in h.get("items", []) if i.get("code") and i.get("key")}
        state = fs.get(uid, "alert2state", "json") or {}
        state, sent, failed = process(doc, state, held, today, send, stamp)
        if os.environ.get("A2_TEST", "").strip().lower() in ("true", "1", "yes"):   # Run workflow 의 [시험 메시지] 체크
            n = len(state.get("w", []))
            if send(f"🔔 트래킹 단지 알림 시험 메시지\n봇 연결 OK · 감시 중인 단지 {n}곳 · {now.strftime('%m-%d %H:%M')} 확인\n(새 실거래가 신고되면 이 대화방으로 묶어서 와요)"):
                sent += 1
            else:
                failed += 1
        total_sent += sent
        total_fail += failed
        print(f"계정 {users}: 감시 {len(state.get('w', []))}곳 · 보낸 메시지 {sent}건 · 실패 {failed}건" + ("" if doc.get("on", 1) else " · 알림 꺼짐(조용히 기록만)"))
        if dry:
            continue
        pub = {"v": 1, "lastRun": now.strftime("%Y-%m-%d %H:%M"), "w": state.get("w", []), "log": state.get("log", [])[-30:],
               "tg": "ok" if not failed else "fail", "bot": "2" if token2 else "1"}
        body = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        if len(body.encode("utf-8")) > 950000:
            for v in state.get("c", {}).values():
                t = v.get("t", {})
                for k in sorted(t)[: len(t) // 2]:
                    del t[k]
            body = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        fs.put(uid, "alert2state", {"json": body, "pub": json.dumps(pub, ensure_ascii=False, separators=(",", ":"))})
    if not users:
        print("트래킹 단지 알림을 시작한 계정이 없습니다. (대시보드 [알림 → 📈 트래킹 단지]에서 시작하세요)")
    print(f"끝: 보낸 메시지 {total_sent}건, 실패 {total_fail}건")
    return 1 if total_fail else 0


if __name__ == "__main__":
    sys.exit(main())
