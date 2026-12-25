#!/usr/bin/env bash
# 배포할 자료 모으기 — 모든 워크플로의 "사이트 배포"가 이 파일 하나를 부릅니다 (예전엔 같은 줄이 워크플로마다 따로 있었음).
#   _site/data = data 폴더 + 배포 때만 만드는 파일(단지 요약 cx · 네이버 검색용 목록) + 바뀐 파일 표 ver.json
# 앞의 두 가지는 실패해도 계속 진행합니다(화면은 그 파일이 없으면 예전 방식으로 읽음).
set -e
cd "$(dirname "$0")/.."
python3 scripts/cx_summary.py || echo "::warning::단지 요약(cx)을 만들지 못했습니다 — 화면은 실거래 파일로 계산합니다"
python3 scripts/naver_lite.py || echo "::warning::네이버 검색용 목록을 만들지 못했습니다 — 화면은 지역 파일을 모두 받습니다"
rm -rf _site
mkdir -p _site
cp -r data _site/data
find _site/data -name '*state.json' -delete
python3 scripts/ver.py _site/data
printf '<!doctype html><meta charset="utf-8"><title>단지 아틀라스 자료</title><p>단지 아틀라스 자료 저장소입니다. 화면은 화면 사이트에서 보세요.</p>' > _site/index.html
echo "배포할 파일 $(find _site -type f | wc -l)개 · $(du -sh _site | cut -f1)"
