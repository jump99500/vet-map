# vet-map

내 위치 근처 동물병원을 강아지·고양이별 점수로 추천하는 웹앱 (용산구).

- 앱: https://jump99500.github.io/vet-map — 아이폰 사파리에서 열고 공유 → 홈 화면에 추가
- 데이터: 매주 월요일 새벽 GitHub Actions가 `collect.py`로 갱신 (Actions → 병원 데이터 갱신 → Run workflow로 바로 돌릴 수도 있음)
- 점수: 구글 별점(후기 수 보정) 70점 + Claude Haiku가 후기를 읽고 판단한 강아지·고양이 적합도 30점. 후기가 바뀐 병원만 다시 분석.
- 시크릿: `GOOGLE_PLACES_KEY` (Places API (New)만 허용), `ANTHROPIC_API_KEY` (없으면 별점만으로 점수)
- 구글 후기 원문은 저장소에 올리지 않는다. 점수·근거 한 줄만.
- 테스트: `python -m unittest test_collect.py` (외부 호출 없음)
