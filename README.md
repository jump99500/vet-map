# vet-map

내 위치 근처 동물병원을 강아지·고양이별 점수로 추천하는 웹앱 (서울 전체).

- 앱: https://jump99500.github.io/vet-map — 아이폰 사파리에서 열고 공유 → 홈 화면에 추가
- 데이터: 매달 2일·16일 새벽 GitHub Actions가 `collect.py`로 갱신 (Actions → 병원 데이터 갱신 → Run workflow로 바로 돌릴 수도 있음)
- 점수: 구글 별점(후기 수 보정) 70점 + Claude Haiku가 후기를 읽고 판단한 강아지·고양이 적합도 30점. 후기가 바뀐 병원만 다시 분석.
- 시크릿: `GOOGLE_PLACES_KEY` (Places API (New)만 허용), `ANTHROPIC_API_KEY` (없으면 별점만으로 점수)
- 구글 후기 원문은 저장소에 올리지 않는다. 점수·근거 한 줄만.
- 테스트: `python -m unittest test_collect.py` (외부 호출 없음)
- 화면: 지금 진료 중(구글 진료 시간, 한국 시간 기준)·24시·야간·일요일 필터, 검색, 즐겨찾기(폰에만 저장)
- 범위: 서울 전체 사각형을 12x12 칸으로, 60곳 꽉 찬 칸은 4칸으로 쪼개 다시 검색. `python collect.py --count`로 요금 없이 요청 수를 미리 셈 (2026-11: 175건)
- 지도: 카카오맵 JavaScript SDK (키는 index.html에, 카카오 개발자 콘솔에서 jump99500.github.io 도메인만 허용). 무료 할당량 안.
- `data/verified.json`: Claude가 채팅에서 웹 검색으로 직접 확인한 메모 (병원 id → note, checked). 자동 갱신 안 됨, 카드에 🔎로 표시.
- 고양이 친화 인증(ISFM): 병원 홈페이지 문구(월 1회 확인, `badge_cache.json`) + 직접 확인한 목록(`ISFM_MANUAL`). 고양이 점수 골드 +8, 실버 +5. `python collect.py --badges`는 구글 조회 없이 표시만 다시 붙임.
