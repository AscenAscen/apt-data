#!/usr/bin/env python3
"""ver.py — 자료 파일마다 '내용 지문'을 적은 표(ver.json)를 만듭니다. (배포할 때만 만들고, 저장소에는 저장하지 않음)

왜 필요한가
  · 화면은 자료 주소 뒤에 ?v=지문 을 붙여 받습니다. 내용이 그대로면 지문도 그대로라서,
    한 번 받은 파일은 휴대폰·PC 에 저장해 둔 것을 계속 씁니다(서버 요청 0번).
  · 예전에는 2시간마다 수집할 때 모든 자료의 주소가 바뀌어 안 바뀐 파일까지 다시 받았습니다.

규칙
  · 실거래(sale/rent) 중 작년·올해 파일 → 파일마다 지문
  · 실거래 중 그보다 오래된 해 → 지역마다 하나로 묶은 지문 (sale/11680/old) — 표가 너무 커지지 않게
  · 매매 덧붙임 자료(salex) → 지역마다 하나로 묶은 지문 (salex/11680/old)
  · 그 밖의 모든 .json → 파일마다 지문

사용법:  python3 scripts/ver.py [자료 폴더]      (기본: data)  → 그 폴더 안에 ver.json
"""
import datetime as dt
import hashlib
import json
import os
import re
import sys

KST = dt.timezone(dt.timedelta(hours=9))
TRADE = re.compile(r"^(sale|rent|salex)/(\d{5})/(\d{4})\.json$")


def fp(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:8]


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "data"
    y0 = dt.datetime.now(KST).year - 1                    # 이 해부터는 파일마다 지문
    out, old = {}, {}
    for d, _, files in os.walk(root):
        for name in files:
            if not name.endswith(".json") or name == "ver.json":
                continue
            full = os.path.join(d, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            m = TRADE.match(rel)
            if m and (int(m.group(3)) < y0 or m.group(1) == "salex"):
                old.setdefault("%s/%s/old" % (m.group(1), m.group(2)), []).append(rel + ":" + fp(full))
            else:
                out[rel] = fp(full)
    for k, parts in old.items():
        out[k] = hashlib.md5("|".join(sorted(parts)).encode()).hexdigest()[:8]
    ver = {"at": dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "y0": y0, "f": dict(sorted(out.items()))}
    with open(os.path.join(root, "ver.json"), "w", encoding="utf-8") as f:
        json.dump(ver, f, ensure_ascii=False, separators=(",", ":"))
    print("[ver] 지문 %d개 (오래된 해 묶음 %d개) → %s/ver.json" % (len(out), len(old), root))


if __name__ == "__main__":
    main()
