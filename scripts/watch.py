#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""자동 수집이 실패하면 텔레그램으로 알리기 (.github/workflows/watch.yml 이 다른 워크플로가 끝날 때마다 부름, 2026.12.24)

  · 잘 되다가 처음 실패했을 때 한 번, 그 뒤 다시 성공했을 때 한 번만 보냅니다 (2시간마다 같은 알림이 오지 않게)
  · "성공"으로 끝났지만 자료를 못 받은 경우(예: KOSIS 접속 안 됨)는 매일 아침 scripts/reminders.py 의 수집 상태 점검이 봅니다

환경변수: WF_NAME, WF_ID, WF_RUN(실행 번호), WF_RESULT, WF_URL, GH_TOKEN, GITHUB_REPOSITORY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
"""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reminders as R

BAD = ("failure", "timed_out", "startup_failure", "action_required")


def previous(repo, wf, run, token):
    """이 실행 바로 앞에 끝난 실행의 결과 ('success' 등). 모르면 ''"""
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/runs?status=completed&per_page=20"
    try:
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json", "User-Agent": "apt-data-watch"})
        with urllib.request.urlopen(req, timeout=30) as r:
            runs = json.load(r).get("workflow_runs") or []
    except Exception as e:  # noqa: BLE001
        print("앞선 실행을 확인하지 못함:", type(e).__name__)
        return ""
    for x in runs:
        if str(x.get("id")) != str(run) and int(x.get("id") or 0) < int(run) and x.get("conclusion") in BAD + ("success",):
            return x["conclusion"]
    return ""


def decide(result, prev):
    if result in BAD:
        return "" if prev in BAD else "fail"
    if result == "success" and prev in BAD:
        return "ok"
    return ""


def main():
    env = lambda k: os.environ.get(k, "").strip()
    name, result = env("WF_NAME"), env("WF_RESULT")
    prev = previous(env("GITHUB_REPOSITORY"), env("WF_ID"), env("WF_RUN"), env("GH_TOKEN")) if result in BAD + ("success",) else ""
    what = decide(result, prev)
    print(f"{name}: {result} (앞선 결과 {prev or '모름'}) → {what or '알릴 것 없음'}")
    if not what:
        return 0
    if what == "fail":
        text = (f"⚠️ 자동 수집이 멈췄어요\n· {name}\n· 결과: {'시간 초과' if result == 'timed_out' else '실패'}\n\n"
                f"어디서 멈췄는지 보기\n{env('WF_URL')}\n\n한 번 실패는 저절로 풀리는 때가 많아요. 내일 아침에도 멈춰 있으면 다시 알려 드려요.")
    else:
        text = f"✅ 자동 수집이 다시 잘 돼요\n· {name}"
    return 0 if R.send_telegram(text, "--dry-run" in sys.argv) else 1


if __name__ == "__main__":
    sys.exit(main())
