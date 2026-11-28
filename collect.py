"""용산구 근처 동물병원을 구글 지도에서 모아 강아지·고양이 점수를 매겨 data/hospitals.json으로 쓴다.

판단(후기를 읽고 동물별로 잘 보는지)은 Claude, 숫자(점수 계산)는 코드.
구글 후기 원문은 저장소에 올리지 않는다 (공개 저장소, 구글 약관). 점수·근거 한 줄만 남긴다.

환경 변수: GOOGLE_PLACES_KEY (필수), ANTHROPIC_API_KEY (없으면 후기 분석 없이 별점만으로 점수)
실행: python collect.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "hospitals.json"
CACHE = DATA / "score_cache.json"

# 서울 전체를 덮는 사각형을 칸으로 나눠 검색. 검색 한 번은 최대 60곳까지라, 60곳이 꽉 찬 칸은 4칸으로 쪼개 다시 찾는다.
SEOUL = {"name": "서울", "low": (37.413, 126.764), "high": (37.715, 127.184)}
GRID = 12  # 처음 12x12 칸 (6x6이면 구글이 덜 관련 있다고 본 병원을 빠뜨림, 2026-11 비교: 12칸이 1,600곳)
MAX_SPLIT = 3  # 칸 쪼개기 최대 깊이
QUERY = "동물병원"
# 1차: 구글이 '동물병원' 유형으로 분류한 곳만 (깔끔), 2차: 유형 제한 없이 (유형이 빠진 병원 보충, is_vet으로 거름)
PASSES = (True,)  # 유형 제한 없는 2차 검색은 12칸에선 거의 안 늘어서 끔 (요청만 2배)
MAX_REQUESTS = 250  # 한 번 돌 때 구글 요청 상한 (무료 사용량 보호. 2026-11 기준 서울 전체 175건, 월 2회 갱신이면 월 350건)

FIELDS = ",".join(
    "places." + f
    for f in [
        "id", "displayName", "formattedAddress", "location", "rating", "userRatingCount",
        "businessStatus", "primaryType", "types", "nationalPhoneNumber", "googleMapsUri",
        "websiteUri", "regularOpeningHours.weekdayDescriptions", "regularOpeningHours.periods", "reviews",
    ]
) + ",nextPageToken"

ANIMALS = ("dog", "cat")
FIT_BONUS = {"전문": 30, "좋음": 20, "보통": 10, "주의": 0}
MODEL = "claude-haiku-5-5"  # 후기 몇 줄 읽는 일이라 Haiku로 충분 (사용자 결정, 비용 절약)
BATCH = 10


class Budget:
    def __init__(self, limit: int):
        self.limit, self.used = limit, 0

    def take(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True


def search(key: str, query: str, low, high, budget: Budget, fields: str = FIELDS, strict: bool = True) -> tuple[list[dict], bool]:
    """(찾은 곳, 60곳이 꽉 차서 더 있을 수 있는지)"""
    places, token = [], None
    for _ in range(3):  # 페이지는 최대 3장(60곳)
        if not budget.take():
            print(f"구글 요청 상한 {budget.limit}건 도달, 검색 중단", file=sys.stderr)
            break
        body = {
            "textQuery": query, "languageCode": "ko", "regionCode": "KR", "pageSize": 20,
            **({"includedType": "veterinary_care", "strictTypeFiltering": True} if strict else {}),
            "locationRestriction": {"rectangle": {
                "low": {"latitude": low[0], "longitude": low[1]},
                "high": {"latitude": high[0], "longitude": high[1]},
            }},
        }
        if token:
            body["pageToken"] = token
        req = urllib.request.Request(
            "https://places.googleapis.com/v1/places:searchText",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Goog-Api-Key": key, "X-Goog-FieldMask": fields},
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
        places += d.get("places", [])
        token = d.get("nextPageToken")
        if not token:
            return places, False
        time.sleep(1)
    return places, bool(token) or len(places) >= 60


def split(low, high, n: int):
    (la0, lo0), (la1, lo1) = low, high
    dla, dlo = (la1 - la0) / n, (lo1 - lo0) / n
    for i in range(n):
        for j in range(n):
            yield (la0 + i * dla, lo0 + j * dlo), (la0 + (i + 1) * dla, lo0 + (j + 1) * dlo)


def search_area(key: str, low, high, budget: Budget, fields: str = FIELDS, strict: bool = True, depth: int = 0) -> list[dict]:
    places, full = search(key, QUERY, low, high, budget, fields, strict)
    if full and depth < MAX_SPLIT:
        for lo, hi in split(low, high, 2):
            places += search_area(key, lo, hi, budget, fields, strict, depth + 1)
    return places


def in_seoul(p: dict) -> bool:
    a = p.get("formattedAddress", "")
    return "서울" in a or "Seoul" in a


VET_WORDS = re.compile(r"병원|의료|메디컬|클리닉|센터|hospital|vet|clinic|animal", re.I)
EXCLUDE = {"(주)쿨캣츠클럽", "더펫컴퍼니용산점", "장수멍멍"}  # 병원이 아닌 곳 (사용자 요청으로 뺌)


def is_vet(p: dict) -> bool:
    name = p.get("displayName", {}).get("text", "")
    if name in EXCLUDE or ("약국" in name and "동물" not in name):
        return False
    # 이름에 병원 같은 말이 없고 후기도 없으면 펫숍·회사일 가능성이 커서 뺀다
    if not VET_WORDS.search(name) and not p.get("userRatingCount"):
        return False
    return p.get("primaryType") == "veterinary_care" or "veterinary_care" in p.get("types", []) or "동물" in name


def collect(key: str) -> list[dict]:
    budget, seen = Budget(MAX_REQUESTS), {}
    for strict in PASSES:
        for low, high in split(SEOUL["low"], SEOUL["high"], GRID):
            for p in search_area(key, low, high, budget, strict=strict):
                if p.get("businessStatus", "OPERATIONAL") == "OPERATIONAL" and in_seoul(p) and is_vet(p):
                    seen[p["id"]] = p
    print(f"구글 요청 {budget.used}건, 병원 {len(seen)}곳", file=sys.stderr)
    return list(seen.values())


def review_texts(p: dict) -> list[str]:
    out = []
    for r in p.get("reviews", []):
        t = (r.get("originalText") or r.get("text") or {}).get("text", "").strip()
        if t:
            out.append(f"[{r.get('rating', '?')}점, {r.get('relativePublishTimeDescription', '')}] {t[:600]}")
    return out


SCHEMA_VERSION = "2"  # 분석 항목이 바뀌면 올림 → 다음 갱신 때 전부 다시 분석 (2: 펫샵 연계 판단 추가)


def fingerprint(p: dict) -> str:
    src = SCHEMA_VERSION + p.get("displayName", {}).get("text", "") + "\n".join(review_texts(p))
    return hashlib.sha256(src.encode("utf-8")).hexdigest()[:16]


SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "hospitals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "dog": {"$ref": "#/$defs/fit"},
                    "cat": {"$ref": "#/$defs/fit"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "summary": {"type": "string"},
                    "petshop": {"type": "boolean"},
                },
                "required": ["id", "dog", "cat", "tags", "summary", "petshop"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["hospitals"],
    "additionalProperties": False,
    "$defs": {
        "fit": {
            "type": "object",
            "properties": {
                "fit": {"type": "string", "enum": list(FIT_BONUS)},
                "reason": {"type": "string"},
            },
            "required": ["fit", "reason"],
            "additionalProperties": False,
        }
    },
}

PROMPT = """반려인이 동물병원을 고를 때 참고할 수 있게, 아래 병원들을 강아지와 고양이 각각에 대해 판단해 줘.
근거는 병원 이름과 구글 후기뿐이다. 후기에 없는 내용은 지어내지 마.

fit 기준:
- 전문: 그 동물 전문 병원이거나(예: 고양이 전문, 캣 클리닉) 후기 여러 개가 그 동물 진료를 특히 칭찬
- 좋음: 그 동물 보호자 후기가 있고 대체로 좋음
- 보통: 그 동물 얘기가 없거나 판단할 근거가 부족 (대부분 이것)
- 주의: 그 동물 진료에 대한 불만(오진, 거친 처치, 과잉진료 등)이 눈에 띔. 고양이 전문 병원이 강아지를 안 보면 강아지는 주의.

reason: 한국어 한 문장, 25자 안팎. 근거가 없으면 "후기에 언급 없음".
tags: 후기에서 확인되는 특징만 0~3개, 짧게 (예: 친절, 설명 꼼꼼, 과잉진료 없음, 건강검진, 응급 대응, 입원 관리, 대형 장비, 가격 부담, 대기 김).
petshop: 펫샵·분양샵을 같이 하거나 연계된 병원이면 true (이름·구글 분류·후기에 분양, 강아지·고양이 판매, 분양 후 접종 연계가 보이면). 유기동물 입양 주선이나 사료·용품 판매만 하는 건 false.
summary: 병원을 한 문장(40자 안팎)으로. 후기가 없으면 "후기 없음".
id는 입력 그대로 돌려줘.
"""


def score_with_claude(batch: list[dict]) -> dict[str, dict]:
    import anthropic

    client = anthropic.Anthropic()
    lines = []
    for p in batch:
        lines.append(f"### id: {p['id']}\n이름: {p['displayName']['text']}\n주소: {p.get('formattedAddress', '')}\n구글 분류: {', '.join(p.get('types', []))}")
        lines += review_texts(p) or ["(후기 없음)"]
    resp = client.messages.create(
        model=MODEL,
        max_tokens=16000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCORE_SCHEMA}},
        messages=[{"role": "user", "content": PROMPT + "\n\n" + "\n".join(lines)}],
    )
    if resp.stop_reason != "end_turn":
        print(f"Claude 응답 중단: {resp.stop_reason}", file=sys.stderr)
        return {}
    text = "".join(b.text for b in resp.content if b.type == "text")
    return {h["id"]: h for h in json.loads(text)["hospitals"]}


def bayes_rating(rating: float | None, count: int | None, prior: float = 4.3, weight: int = 10) -> float:
    """후기 수가 적은 병원의 별점을 평균 쪽으로 당긴다 (후기 3개짜리 5.0점이 무조건 1등이 되지 않게)."""
    n = count or 0
    return (prior * weight + (rating or prior) * n) / (weight + n)


def animal_score(rating, count, fit: str) -> int:
    base = min(max((bayes_rating(rating, count) - 3.5) / 1.5, 0), 1) * 70
    return round(base + FIT_BONUS.get(fit, 10))


def periods(p: dict) -> list[list[int]]:
    """구글 진료 시간을 [여는 요일, 여는 분, 닫는 요일, 닫는 분]으로 (요일 0=일요일, 닫는 요일 -1 = 24시간). 앱이 '지금 진료 중'을 계산."""
    out = []
    for x in p.get("regularOpeningHours", {}).get("periods", []):
        o, c = x.get("open", {}), x.get("close")
        om = o.get("hour", 0) * 60 + o.get("minute", 0)
        if c is None:
            out.append([o.get("day", 0), om, -1, 0])
        else:
            out.append([o.get("day", 0), om, c.get("day", 0), c.get("hour", 0) * 60 + c.get("minute", 0)])
    return out


def hours_tags(p: dict) -> list[str]:
    days = p.get("regularOpeningHours", {}).get("weekdayDescriptions", [])
    tags = []
    ps = periods(p)
    if (days and all("24시간" in d for d in days)) or any(c == -1 for _, _, c, _ in ps):
        tags.append("24시")
    elif any(cd != od or cm >= 21 * 60 for od, _, cd, cm in ps):
        tags.append("야간 진료")
    sun = next((d for d in days if d.startswith("일요일")), "")
    if sun and "휴무" not in sun:
        tags.append("일요일 진료")
    return tags


def gu(address: str) -> str:
    m = re.search(r"(\S+구)(?:\s|$)", address)
    return m.group(1) if m else ""


def build(places: list[dict], cache: dict, use_claude: bool) -> list[dict]:
    todo = [p for p in places if cache.get(p["id"], {}).get("fp") != fingerprint(p)]
    if use_claude and todo:
        print(f"Claude로 새로 분석할 병원 {len(todo)}곳", file=sys.stderr)
        for i in range(0, len(todo), BATCH):
            chunk = todo[i : i + BATCH]
            try:
                got = score_with_claude(chunk)
            except Exception as e:  # 분석 실패해도 별점 점수로 계속
                print(f"Claude 분석 실패: {e}", file=sys.stderr)
                got = {}
            for p in chunk:
                if p["id"] in got:
                    cache[p["id"]] = {"fp": fingerprint(p), **{k: got[p["id"]][k] for k in ("dog", "cat", "tags", "summary", "petshop")}}

    out = []
    for p in places:
        c = cache.get(p["id"], {})
        if c.get("petshop"):  # 펫샵 연계 병원은 아예 뺌 (사용자 결정)
            continue
        rating, count = p.get("rating"), p.get("userRatingCount", 0)
        item = {
            "id": p["id"],
            "name": p["displayName"]["text"],
            "address": p.get("formattedAddress", ""),
            "lat": p["location"]["latitude"],
            "lng": p["location"]["longitude"],
            "rating": rating,
            "reviews": count,
            "phone": p.get("nationalPhoneNumber", ""),
            "google": p.get("googleMapsUri", ""),
            "website": p.get("websiteUri", ""),
            "hours": p.get("regularOpeningHours", {}).get("weekdayDescriptions", []),
            "periods": periods(p),
            "gu": gu(p.get("formattedAddress", "")),
            "tags": hours_tags(p) + c.get("tags", []),
            "summary": c.get("summary", ""),
        }
        for a in ANIMALS:
            fit = c.get(a, {}).get("fit", "보통")
            item[a] = {"score": animal_score(rating, count, fit), "fit": fit, "reason": c.get(a, {}).get("reason", "")}
        out.append(item)
    out.sort(key=lambda x: -max(x["dog"]["score"], x["cat"]["score"]))
    return out


# 고양이 친화 병원(ISFM Cat Friendly Clinic) 표시. 공식 목록 사이트는 자동 조회가 막혀 있어서
# ① 병원 홈페이지에서 인증 문구를 찾고 ② 홈페이지·기사로 확인한 곳은 이름으로 직접 넣는다 (2026-11-29).
BADGES = DATA / "badge_cache.json"
ISFM_MANUAL = {
    "VIP동물의료센터 청담점": "gold", "VIP동물의료센터 노원점": "gold", "VIP동물의료센터 동대문점": "gold",
    "VIP동물의료센터 서초점": "gold", "VIP동물의료센터 성북점": "gold",  # 'VIP 전 지점 골드' (vipah.co.kr)
    "서울탑동물병원": "gold", "24시 연 동물의료센터": "gold", "동물의료센터24인치": "gold",
    "24시 월드펫동물메디컬센터": "gold",
    "아떼꼬떼 동물병원": "gold",  # 홈페이지 'ISFM Gold 인증' (자바스크립트 페이지라 자동 확인 실패)
}
ISFM_BONUS = {"gold": 8, "silver": 5, "bronze": 3}  # 고양이 점수에만 더함 (최대 100)
ISFM_LABEL = {"gold": "ISFM 골드", "silver": "ISFM 실버", "bronze": "ISFM 브론즈", "claim": "고양이 친화 표방"}
SKIP_SITE = re.compile(r"blog\.naver|instagram|facebook|kakao|youtube|naver\.me|band\.us|modoo\.at|linktr", re.I)
ISFM_TEXT = re.compile(r"ISFM|Cat\s*Friendly\s*Clinic|고양이\s*친화\s*(병원|인증|클리닉)|캣\s*프렌들리", re.I)
ISFM_LEVEL = re.compile(r"골드|gold|실버|silver|브론즈|bronze", re.I)
LEVEL_KO = {"골드": "gold", "실버": "silver", "브론즈": "bronze"}


def isfm_from_text(text: str) -> str:
    """홈페이지 글에서 인증 등급. 문구 근처에 등급이 없으면 'claim'(표방만), 문구가 없으면 ''."""
    m = ISFM_TEXT.search(text)
    if not m:
        return ""
    lv = ISFM_LEVEL.search(text[max(0, m.start() - 300): m.end() + 300])
    if not lv:
        return "claim"
    w = lv.group(0).lower()
    return LEVEL_KO.get(w, w)


def fetch_site(url: str) -> str | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read(800_000).decode("utf-8", "ignore")
    except Exception:
        return None


def apply_badges(hospitals: list[dict]) -> None:
    """홈페이지 확인은 한 달에 한 번만 (badge_cache.json). 고양이 점수에 가산점, 태그 추가."""
    import concurrent.futures as cf

    cache = json.loads(BADGES.read_text(encoding="utf-8")) if BADGES.exists() else {}
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    todo = [h for h in hospitals if h.get("website") and not SKIP_SITE.search(h["website"])
            and cache.get(h["id"], {}).get("checked") != month]
    with cf.ThreadPoolExecutor(16) as ex:
        for h, text in zip(todo, ex.map(lambda h: fetch_site(h["website"]), todo)):
            if text is not None:
                cache[h["id"]] = {"level": isfm_from_text(text), "checked": month}
    for h in hospitals:
        level = ISFM_MANUAL.get(h["name"]) or cache.get(h["id"], {}).get("level", "")
        h["isfm"] = level
        h["tags"] = [t for t in h["tags"] if t not in ISFM_LABEL.values()]
        if level:
            h["tags"].insert(0, ISFM_LABEL[level])
        c = h["cat"]
        c["score"] = min(100, animal_score(h["rating"], h["reviews"], c["fit"]) + ISFM_BONUS.get(level, 0))
    live = {h["id"] for h in hospitals}
    BADGES.write_text(json.dumps({k: v for k, v in cache.items() if k in live}, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"ISFM 표시: {sum(1 for h in hospitals if h['isfm'] in ISFM_BONUS)}곳 인증, {sum(1 for h in hospitals if h['isfm'] == 'claim')}곳 표방", file=sys.stderr)


# 펫샵 연계 병원 빼기 (사용자 결정, 2026-11-29). Claude 판단(petshop)에 더해 이름·요약에 드러난 곳도 코드로 뺀다.
PETSHOP = re.compile(r"펫샵|펫숍|애견샵|애견숍|분양샵|pet\s*shop|petshop|분양", re.I)
NOT_PETSHOP = re.compile(r"유기|입양|구조")


def is_petshop(h: dict) -> bool:
    if PETSHOP.search(h["name"]):
        return True
    s = h.get("summary", "")
    return bool(PETSHOP.search(s)) and not NOT_PETSHOP.search(s)


def drop_petshops(hospitals: list[dict]) -> list[dict]:
    gone = [h["name"] for h in hospitals if is_petshop(h)]
    if gone:
        print(f"펫샵 연계로 뺌: {', '.join(gone)}", file=sys.stderr)
    return [h for h in hospitals if not is_petshop(h)]


def count_only(key: str) -> None:
    """요금이 안 드는 ID만 검색으로 요청 수·병원 수를 미리 세 본다: python collect.py --count"""
    budget, ids = Budget(MAX_REQUESTS), set()
    for strict in PASSES:
        for low, high in split(SEOUL["low"], SEOUL["high"], GRID):
            ids |= {p["id"] for p in search_area(key, low, high, budget, "places.id,nextPageToken", strict)}
    print(f"요청 {budget.used}건, 병원(서울 밖·펫숍 거르기 전) {len(ids)}곳")


def main() -> int:
    key = os.environ.get("GOOGLE_PLACES_KEY", "")
    if not key:
        print("GOOGLE_PLACES_KEY가 없습니다", file=sys.stderr)
        return 1
    if "--count" in sys.argv:
        count_only(key)
        return 0
    if "--badges" in sys.argv:  # 구글 조회 없이 기존 데이터에 고양이 친화 표시만 다시 붙임
        d = json.loads(OUT.read_text(encoding="utf-8"))
        d["hospitals"] = drop_petshops(d["hospitals"])
        apply_badges(d["hospitals"])
        OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return 0
    use_claude = bool(os.environ.get("ANTHROPIC_API_KEY"))
    if not use_claude:
        print("ANTHROPIC_API_KEY가 없어 후기 분석 없이 별점으로만 점수를 매깁니다", file=sys.stderr)

    DATA.mkdir(exist_ok=True)
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    places = collect(key)
    if not places:
        print("병원을 하나도 못 찾았습니다 (기존 데이터 유지)", file=sys.stderr)
        return 1
    hospitals = build(places, cache, use_claude)
    hospitals = drop_petshops(hospitals)
    apply_badges(hospitals)
    live = {p["id"] for p in places}
    cache = {k: v for k, v in cache.items() if k in live}
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    OUT.write_text(json.dumps({
        "area": SEOUL["name"],
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "hospitals": hospitals,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {len(hospitals)}곳", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
