#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""오늘 이 수집을 할 차례인지 — 워크플로가 매일 부르고, 할 일이 없으면 바로 끝냅니다 (2026.12.24)

  · 일주일에 한 번이면 되는 수집(공급·인구이동·금리)은 정한 요일에만 하되, 지난번에 실패했으면 다음 날 그것만 다시 합니다
      → 예전엔 화요일에 KOSIS 접속이 한 번 안 되면 다음 화요일까지 일주일을 기다렸음
  · 건축물대장은 남은 일이 있을 때(또는 지난번에 일찍 멈췄을 때)만, 없으면 월요일에 새 단지만 확인
  · 직접 누른 실행(workflow_dispatch)은 늘 모두 함

사용:  python scripts/due.py supply movein        → GITHUB_OUTPUT 에  supply=true  movein=false  any=true  를 적음
"""
import datetime as dt
import json
import os
import sys

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
KST = dt.timezone(dt.timedelta(hours=9))
# 이름 → (상태 파일, 정한 요일(0=월), 며칠 지나면 요일과 상관없이 할지)
JOBS = {
    "supply": ("supply_status.json", 0, 8),
    "movein": ("movein_status.json", 0, 8),
    "migration": ("migration_status.json", 1, 8),
    "macro": ("macro_status.json", 1, 8),
}


def load(name):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def due(name, now, manual=False):
    """→ (할지, 까닭)"""
    if manual:
        return True, "직접 실행"
    if name == "bldg":
        s = load("bldg_status.json") or {}
        if not s:
            return True, "처음"
        if s.get("left"):
            return True, "남은 지번 %s곳" % s["left"]
        if s.get("stop") or s.get("tempSkipped"):
            return True, "지난번에 일찍 멈춤"
        if now.weekday() == 0 and now.hour < 12:
            return True, "월요일 새 단지 확인"
        return False, "남은 일 없음"
    file, dow, days = JOBS[name]
    s = load(file)
    if not s:
        return True, "처음"
    if not s.get("ok"):
        return True, "지난번 실패 → 다시"
    try:
        at = dt.datetime.strptime(str(s.get("asOf"))[:10], "%Y-%m-%d").date()
    except ValueError:
        return True, "마지막 날짜를 모름"
    age = (now.date() - at).days
    if age >= days:
        return True, "%d일 지남" % age
    if now.weekday() == dow and age >= 1:
        return True, "정한 요일"
    return False, "%d일 전에 받음" % age


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("-")]
    now = dt.datetime.now(KST)
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    out, any_ = [], False
    for n in names:
        yes, why = due(n, now, manual)
        any_ = any_ or yes
        print("%s %s — %s" % ("▶" if yes else "·", n, why))
        out.append("%s=%s" % (n, "true" if yes else "false"))
    out.append("any=%s" % ("true" if any_ else "false"))
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
    else:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
