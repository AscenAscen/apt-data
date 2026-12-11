# 단지 아틀라스 — 자료 저장소 (apt-data)

이 저장소는 **자료와 자동 수집만** 맡습니다. 화면(사이트 코드)은 `apt-dashboard-pro` 저장소에 있습니다.

| 폴더 | 내용 |
|---|---|
| `data/` | 실거래·세대수·공급·인구 등 모든 자료. 자료 사이트(`https://ascenascen.github.io/apt-data/data/…`)로 배포됩니다 |
| `scripts/` | 자동 수집 프로그램 (실거래, 건축물대장, 공급, 인구이동, 알림 …) |
| `config/regions.csv` | 수집할 지역 목록 |
| `kapt/` | K-apt 엑셀 올리는 곳 (꼭 필요할 때만 — 올릴 때마다 약 12MB가 기록에 영원히 남음) |
| `kb/` | 안내문만 (KB 는 엑셀이 아니라 `data/kb_weekly.json` 만 올림) |

## 직접 올리는 자료
- KB 주간: 사이트 시장 신호 탭 → [저장소용 파일 받기] → 이 저장소 `data/` 에 `kb_weekly.json` 올리기
- 네이버 단지 목록: 이 저장소 `data/naver/` 에 올리기

## 용량 규칙
- 이 저장소는 자료가 쌓이기만 하는 곳이라, 몇 년 뒤 무거워지면 **기록만 비우고 새로 시작**해도 화면에는 영향이 없습니다.
- 크기 확인: 브라우저에서 `https://api.github.com/repos/AscenAscen/apt-data` → `"size"` (KB)
