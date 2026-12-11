#!/usr/bin/env python3
"""reminders.py — 정기 점검 알림 (매일 아침 한 번 실행, 보낼 게 있을 때만 텔레그램)

알리는 것 (config/reminders.json 에서 날짜·주기를 바꿀 수 있음)
  1) K-apt 세대수 엑셀 갱신 — 1·4·7·10월 1일. 단, 엑셀 자료 날짜가 60일 안쪽이면 그 분기는 건너뜀
  2) 브이월드 지도 키 만료 — 만료 30일 전 · 7일 전 · 1일 전 · 만료 뒤
  3) KB 주간 json — 마지막 주가 30일 넘게 지났을 때 (한 달에 한 번만)

같은 알림은 두 번 보내지 않습니다(data/reminders_state.json 에 기록 — 사이트에는 배포 안 됨).
사이트(가이드·설정 탭)가 읽는 요약은 data/reminders_status.json 에 씁니다.

사용법:  python scripts/reminders.py            (보낼 게 있으면 보냄)
         python scripts/reminders.py --dry-run  (보내지 않고 화면에만)
         python scripts/reminders.py --force kapt (오늘이 그날이 아니어도 그 알림을 한 번 보내 보기: kapt · vworld · kb)
환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
KST = dt.timezone(dt.timedelta(hours=9))
CONF_FILE = os.path.join(ROOT, "config", "reminders.json")
STATE = os.path.join(DATA, "reminders_state.json")
STATUS = os.path.join(DATA, "reminders_status.json")
REPO = os.environ.get("GITHUB_REPOSITORY") or "AscenAscen/apt-data"
SITE = "https://ascenascen.github.io/apt-dashboard-pro/"

DEFAULT = {
    "kapt_months": [1, 4, 7, 10],          # 이 달 1일(이후 첫 실행)에 K-apt 갱신 알림
    "kapt_skip_days": 60,                  # 엑셀 자료가 이 날짜 수보다 새것이면 그 분기는 건너뜀
    "kapt_download": "https://www.k-apt.go.kr/web/board/webReference/boardView.do?seq=20&boardSecret=0&boardType=03&pageNo=1&keyword=&board_pwd=&scodeT=04",
    "kapt_info": "https://www.data.go.kr/data/15073269/fileData.do",
    "vworld_key_expires": "2027-05-19",    # 브이월드 키 만료일 — 연장하면 여기 날짜를 바꾸세요
    "vworld_warn_days": [30, 7, 1],
    "vworld_url": "https://www.vworld.kr/dev/v4dv_2ddataguide2_s001.do",
    "kb_days": 30,
}


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def d(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def send_telegram(text, dry):
    if dry:
        print("── (보내지 않음) ──\n" + text + "\n──────────")
        return True
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 가 비어 있어 보내지 못했습니다.")
        return False
    body = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body), timeout=30) as r:
            return json.load(r).get("ok", False)
    except Exception as e:
        print(f"텔레그램 보내기 실패: {type(e).__name__}")
        return False


def quarter_start(today, months):
    """오늘 기준 가장 최근의 알림 달 1일 (예: 2월 10일 → 1월 1일)"""
    for back in range(0, 13):
        y, m = divmod(today.year * 12 + today.month - 1 - back, 12)
        if m + 1 in months:
            return dt.date(y, m + 1, 1)
    return dt.date(today.year, 1, 1)


def next_quarter(today, months):
    for fwd in range(1, 14):
        y, m = divmod(today.year * 12 + today.month - 1 + fwd, 12)
        if m + 1 in months:
            return dt.date(y, m + 1, 1)
    return None


def new_since(since):
    """엑셀 자료 날짜 이후 입주(예정월)한 청약홈 단지 — '이번엔 건너뛰어도 될지' 판단용"""
    sup = load(os.path.join(DATA, "supply.json"), {}).get("items", [])
    if not since:
        return 0, 0
    lo = since.year * 100 + since.month
    now = dt.datetime.now(KST).date()
    hi = now.year * 100 + now.month
    n = hh = 0
    for it in sup:
        mv = it.get("mv") or 0
        if lo < mv <= hi and (it.get("hh") or 0) >= 100:
            n += 1
            hh += it.get("hh") or 0
    return n, hh


def main():
    dry = "--dry-run" in sys.argv
    force = sys.argv[sys.argv.index("--force") + 1] if "--force" in sys.argv and sys.argv.index("--force") + 1 < len(sys.argv) else ""
    conf = dict(DEFAULT, **load(CONF_FILE, {}))
    now = dt.datetime.now(KST)
    today = now.date()
    state = load(STATE, {})
    sent = state.setdefault("sent", {})
    out = []

    # 1) K-apt
    kf = load(os.path.join(DATA, "kapt_file_status.json"), {}) or {}
    m8 = re.search(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})", str(kf.get("file") or ""))
    fdate = d(kf.get("fileDate")) or (d(f"{m8.group(1)}-{m8.group(2)}-{m8.group(3)}") if m8 else None) or d(kf.get("updated"))   # 자료 날짜 → 파일 이름 앞 8자리 → 변환한 날
    age = (today - fdate).days if fdate else None
    qs = quarter_start(today, conf["kapt_months"])
    qkey = f"kapt-{qs.isoformat()}"
    n_new, hh_new = new_since(fdate)
    fresh = age is not None and age < conf["kapt_skip_days"]
    kapt_due = (age is None or age >= 90)
    if force == "kapt" or (qkey not in sent and today >= qs):
        if fresh and force != "kapt":
            sent[qkey] = "건너뜀(최근에 올림)"
            print(f"[K-apt] {qs} 분기 알림 건너뜀 — 엑셀 자료가 {age}일 전 것")
        else:
            msg = ("📦 K-apt 세대수 엑셀 갱신할 때예요\n"
                   f"· 지금 엑셀: {kf.get('file') or '없음'} ({age if age is not None else '?'}일 전 자료)\n"
                   f"· 그 뒤로 입주한 100세대 이상 단지: {n_new}곳 ({hh_new:,}세대) — 0곳이면 이번엔 건너뛰어도 괜찮아요\n\n"
                   f"① 엑셀 받기 (K-apt 자료실)\n{conf['kapt_download']}\n\n"
                   f"② Releases 에 올리기 (첨부 → Publish)\nhttps://github.com/{REPO}/releases/new\n\n"
                   "자세한 순서: 사이트 → 가이드·설정 → K-apt 엑셀 갱신")
            if send_telegram(msg, dry):
                sent[qkey] = now.strftime("%Y-%m-%d %H:%M"); out.append("kapt")

    # 2) 브이월드 키
    vexp = d(conf.get("vworld_key_expires"))
    vleft = (vexp - today).days if vexp else None
    if vexp is not None:
        stage = None
        if vleft <= 0:
            stage = "expired"
        else:
            for w in sorted(conf["vworld_warn_days"]):
                if vleft <= w:
                    stage = f"d{w}"; break
        vkey = f"vworld-{vexp}-{stage}"
        if force == "vworld" or (stage and vkey not in sent):
            msg = (("⛔ 브이월드 지도 키가 만료됐어요" if (vleft or 0) <= 0 else f"🗺 브이월드 지도 키 만료 {vleft}일 전이에요") +
                   f"\n· 만료일: {vexp}\n· 연장하지 않으면 3D·위성지도 탭이 멈춰요\n\n"
                   f"브이월드 → 마이페이지 → 인증키 관리에서 [연장]\n{conf['vworld_url']}\n\n"
                   f"연장한 뒤에는 자료 저장소의 config/reminders.json 에서 vworld_key_expires 날짜를 새 만료일로 바꿔 주세요.")
            if send_telegram(msg, dry):
                sent[vkey] = now.strftime("%Y-%m-%d %H:%M"); out.append("vworld")

    # 3) KB 주간
    kb = load(os.path.join(DATA, "kb_weekly.json"), {}) or {}
    kl = str(kb.get("last") or "")
    kbd = d(f"{kl[:4]}-{kl[4:6]}-{kl[6:8]}") if len(kl) >= 8 else None
    kage = (today - kbd).days if kbd else None
    kkey = f"kb-{today:%Y-%m}"
    kb_due = kage is None or kage > conf["kb_days"]
    if force == "kb" or (kb_due and kkey not in sent):
        msg = ("📈 KB 주간 시계열을 올릴 때예요\n"
               f"· 지금 자료: {kbd or '없음'} 주 ({kage if kage is not None else '?'}일 전)\n\n"
               "① KB부동산 데이터허브에서 주간 시계열 엑셀 받기\n"
               f"② 사이트 시장 신호 탭에서 엑셀 고르기 → [저장소용 파일 받기]\n{SITE}\n"
               f"③ 받은 kb_weekly.json 을 자료 저장소 data 폴더에 올리기\nhttps://github.com/{REPO}/upload/main/data")
        if send_telegram(msg, dry):
            sent[kkey] = now.strftime("%Y-%m-%d %H:%M"); out.append("kb")

    # 오래된 기록 정리 (1년 넘은 것)
    for k in list(sent):
        v = d(str(sent[k])[:10])
        if v and (today - v).days > 400:
            sent.pop(k, None)

    status = {
        "at": now.strftime("%Y-%m-%d %H:%M"),
        "kapt": {"file": kf.get("file"), "fileDate": fdate.isoformat() if fdate else None, "ageDays": age, "due": kapt_due,
                 "nextReminder": (qs if qkey not in sent else next_quarter(today, conf["kapt_months"])).isoformat(),
                 "newSince": n_new, "newSinceHh": hh_new, "source": kf.get("source"),
                 "download": conf["kapt_download"], "info": conf["kapt_info"], "upload": f"https://github.com/{REPO}/releases/new",
                 "actions": f"https://github.com/{REPO}/actions/workflows/kapt.yml"},
        "vworld": {"expires": vexp.isoformat() if vexp else None, "daysLeft": vleft, "url": conf["vworld_url"]},
        "kb": {"last": kbd.isoformat() if kbd else None, "ageDays": kage, "due": kb_due},
    }
    if not dry:
        write(STATE, state)
        write(STATUS, status)
    print(f"[정기 점검] K-apt {age}일 전 자료 · 브이월드 {vleft}일 남음 · KB {kage}일 전 · 보낸 알림: {', '.join(out) or '없음'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
