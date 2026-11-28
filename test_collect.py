"""외부 API 없이 점수 계산만 확인한다."""

import unittest

import collect


class ScoreTest(unittest.TestCase):
    def test_few_reviews_pulled_to_average(self):
        # 후기 3개 5.0점이 후기 80개 4.8점보다 높으면 안 됨
        self.assertLess(collect.animal_score(5.0, 3, "보통"), collect.animal_score(4.8, 80, "보통"))

    def test_fit_bonus_order(self):
        s = [collect.animal_score(4.6, 30, f) for f in ("전문", "좋음", "보통", "주의")]
        self.assertEqual(s, sorted(s, reverse=True))

    def test_range(self):
        self.assertEqual(collect.animal_score(None, 0, "주의"), round((4.3 - 3.5) / 1.5 * 70))
        self.assertLessEqual(collect.animal_score(5.0, 10000, "전문"), 100)
        self.assertGreaterEqual(collect.animal_score(1.0, 10000, "주의"), 0)

    def test_hours_tags(self):
        p = {"regularOpeningHours": {"weekdayDescriptions": [f"{d}요일: 24시간 영업" for d in "월화수목금토일"]}}
        self.assertEqual(collect.hours_tags(p), ["24시", "일요일 진료"])
        p = {"regularOpeningHours": {"weekdayDescriptions": ["월요일: 오전 9:00 ~ 오후 7:00", "일요일: 휴무일"]}}
        self.assertEqual(collect.hours_tags(p), [])

    def test_cache_skips_unchanged(self):
        p = {"id": "x", "displayName": {"text": "가나동물병원"}, "location": {"latitude": 37.5, "longitude": 127.0},
             "rating": 4.5, "userRatingCount": 20, "reviews": [{"rating": 5, "text": {"text": "고양이 잘 봐요"}}]}
        cache = {"x": {"fp": collect.fingerprint(p), "dog": {"fit": "보통", "reason": "-"},
                       "cat": {"fit": "전문", "reason": "고양이 칭찬"}, "tags": ["친절"], "summary": "s"}}
        out = collect.build([p], cache, use_claude=True)  # 캐시가 맞으면 Claude를 부르지 않음
        self.assertEqual(out[0]["cat"]["fit"], "전문")
        self.assertEqual(out[0]["tags"], ["친절"])

    def test_not_vet_filtered(self):
        shop = {"displayName": {"text": "장수멍멍"}, "primaryType": "veterinary_care", "userRatingCount": 0}
        vet = {"displayName": {"text": "가나동물병원"}, "primaryType": "veterinary_care", "userRatingCount": 0}
        named_with_reviews = {"displayName": {"text": "FLYING PET"}, "types": ["veterinary_care"], "userRatingCount": 53}
        self.assertFalse(collect.is_vet(shop))
        self.assertTrue(collect.is_vet(vet))
        self.assertTrue(collect.is_vet(named_with_reviews))
        self.assertFalse(collect.is_vet({"displayName": {"text": "(주)쿨캣츠클럽"}, "primaryType": "veterinary_care", "userRatingCount": 5}))

    def test_periods_and_night(self):
        p = {"regularOpeningHours": {"periods": [
            {"open": {"day": 1, "hour": 10, "minute": 0}, "close": {"day": 1, "hour": 22, "minute": 0}}]}}
        self.assertEqual(collect.periods(p), [[1, 600, 1, 1320]])
        self.assertIn("야간 진료", collect.hours_tags(p))
        always = {"regularOpeningHours": {"periods": [{"open": {"day": 0, "hour": 0, "minute": 0}}]}}
        self.assertEqual(collect.hours_tags(always)[0], "24시")

    def test_gu(self):
        self.assertEqual(collect.gu("서울특별시 마포구 독막로 295"), "마포구")
        self.assertEqual(collect.gu("Mapodaero11-gil, 35, Mapo-gu, 서울특별시"), "")

    def test_isfm_text(self):
        self.assertEqual(collect.isfm_from_text("ISFM 고양이 친화병원 골드레벨 인증"), "gold")
        self.assertEqual(collect.isfm_from_text("Cat Friendly Clinic Silver"), "silver")
        self.assertEqual(collect.isfm_from_text("고양이 친화 병원을 지향합니다"), "claim")
        self.assertEqual(collect.isfm_from_text("강아지 미용"), "")

    def test_petshop(self):
        self.assertTrue(collect.is_petshop({"name": "연동물병원펫샵", "summary": ""}))
        self.assertTrue(collect.is_petshop({"name": "도그마루", "summary": "분양샵과 진료를 함께 운영"}))
        self.assertFalse(collect.is_petshop({"name": "둔촌동물병원", "summary": "유기동물 분양과 길고양이 보호"}))
        self.assertFalse(collect.is_petshop({"name": "한사랑동물병원", "summary": "고양이 진료 칭찬"}))


if __name__ == "__main__":
    unittest.main()
