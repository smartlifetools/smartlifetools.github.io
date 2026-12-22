
import os
import json
import hashlib
import time
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
from urllib.request import urlopen, Request
from urllib.error import HTTPError

# Smart Life Tools
# 세금 관련 법령 자동 수집 및 변경 감지 V2

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

LAWS_FILE = DATA / "tax-laws.json"
HISTORY_FILE = DATA / "tax-history.json"

OC = os.environ.get("LAW_API_OC", "").strip()

KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST).isoformat(timespec="seconds")
TODAY = datetime.now(KST).strftime("%Y%m%d")

BASE_URL = "https://www.law.go.kr/DRF/"

LAW_NAMES = [
    "소득세법",
    "소득세법 시행령",
    "지방세법",
    "조세특례제한법",
    "조세특례제한법 시행령"
]


def load_json(path, default):
    if not path.exists():
        return default

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)

    temp = path.with_suffix(".tmp")

    with temp.open("w", encoding="utf-8") as f:
        json.dump(
            data,
            f,
            ensure_ascii=False,
            indent=2
        )

    temp.replace(path)


def normalize(value):
    return "".join(str(value or "").split())

def request_api(endpoint, params):
    params = dict(params)
    target = params.pop("target")
    params = {
        "OC": OC,
        "target": target,
        "type": "JSON",
        **params
    }

    url = BASE_URL + endpoint + "?" + urlencode(params)
    for attempt in range(3):
        try:
            req = Request(
                url,
                headers={
                    "User-Agent": "SmartLifeTools/1.0",
                    "Accept": "application/json"
                }
            )

            with urlopen(req, timeout=60) as response:
                status = response.status
                raw = response.read().decode("utf-8-sig")
                print("최종 응답 URL:", response.geturl().replace(OC, "***"))
            print("HTTP 상태:", status)

            result = json.loads(raw)

            if not isinstance(result, dict):
                raise ValueError("잘못된 JSON 구조")

            print("응답 최상위 항목:", list(result.keys()))
            print("API 메시지:", str(result.get("msg", "")).replace(OC, "***"))
            
            time.sleep(1)
            return result

        except HTTPError as error:
            print("HTTP 오류 코드:", error.code)

        except Exception as error:
            print("응답 처리 오류:", type(error).__name__)
            reason = str(getattr(error, "reason", ""))
            if OC:
                reason = reason.replace(OC, "***")
            print("상세 오류 원인:", reason)

        if attempt < 2:
            time.sleep(3 * (attempt + 1))

    raise RuntimeError("법제처 API 호출 실패")


def search_law(name):
    for query in ['"' + name + '"', name]:

        result = request_api(
            "lawSearch.do",
            {
                "target": "law",
                "search": 1,
                "query": query,
                "display": 100,
                "sort": "efdes",
                "page": 1
            }
        )

        root = result.get("LawSearch")

        if not isinstance(root, dict):
            print("법령 검색 응답 구조 불일치")
            continue

        print("검색 응답 항목:", list(root.keys()))
        print("전체 검색 건수:", root.get("totalCnt"))

        laws = root.get("law", [])

        if isinstance(laws, dict):
            laws = [laws]

        if not isinstance(laws, list):
            continue

        print("반환된 법령 수:", len(laws))

        if laws and isinstance(laws[0], dict):
            print("법령 데이터 항목:", list(laws[0].keys()))

        matches = []

        for item in laws:
            if not isinstance(item, dict):
                continue

            law_name = (
                item.get("법령명한글")
                or item.get("법령명_한글")
                or item.get("법령명")
                or ""
            )

            if normalize(law_name) == normalize(name):
                matches.append(item)

        print("정확한 법령명 일치 건수:", len(matches))

        effective = []

        for item in matches:
            date = str(
                item.get("시행일자", "")
            ).replace("-", "").replace(".", "")

            if len(date) == 8 and date.isdigit():
                if date <= TODAY:
                    effective.append(item)

        if effective:
            effective.sort(
                key=lambda x: (
                    str(x.get("시행일자", "")),
                    str(x.get("공포일자", ""))
                ),
                reverse=True
            )

            return effective[0]

    raise RuntimeError(
        f"현행법령 검색 실패: {name}"
    )


def get_law(name):
    item = search_law(name)

    mst = item.get("법령일련번호")

    if not mst:
        raise RuntimeError(
            f"법령 일련번호 확인 실패: {name}"
        )

    result = request_api(
        "lawService.do",
        {
            "target": "law",
            "MST": mst
        }
    )

    law = result.get("법령")

    if not isinstance(law, dict):
        raise RuntimeError(
            f"법령 본문 조회 실패: {name}"
        )

    articles = law.get("조문")
    supplementary = law.get("부칙", {})

    if not articles:
        raise RuntimeError(
            f"법령 조문 확인 실패: {name}"
        )

    content = {
        "articles": articles,
        "supplementary": supplementary
    }

    raw = json.dumps(
        content,
        ensure_ascii=False,
        sort_keys=True
    )

    fingerprint = hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()

    print("법령 수집 성공:", name)
    print("시행일:", item.get("시행일자"))

    return {
        "name": name,
        "law_id": item.get("법령ID"),
        "mst": mst,
        "promulgation_date": item.get("공포일자"),
        "effective_date": item.get("시행일자"),
        "fingerprint": fingerprint,
        "content": content
    }


def main():
    if not OC:
        raise RuntimeError(
            "LAW_API_OC 인증정보가 없습니다."
        )

    print("API 인증정보 등록 확인 완료")

    old = load_json(LAWS_FILE, {})
    history = load_json(HISTORY_FILE, [])

    previous = {
        item["name"]: item
        for item in old.get("laws", [])
    }

    current = []
    changes = []

    for name in LAW_NAMES:
        print("------------------------")
        print("법령 확인 중:", name)

        item = get_law(name)
        before = previous.get(name)

        item["last_checked"] = NOW

        if before is None:
            item["last_changed"] = None
            item["first_collected"] = NOW

        else:
            item["first_collected"] = before.get(
                "first_collected", NOW
            )

            changed = (
                before.get("fingerprint")
                != item["fingerprint"]
                or before.get("effective_date")
                != item["effective_date"]
                or before.get("mst")
                != item["mst"]
            )

            if changed:
                item["last_changed"] = NOW

                changes.append({
                    "name": name,
                    "detected_at": NOW,
                    "old_mst": before.get("mst"),
                    "new_mst": item["mst"],
                    "old_effective_date": before.get(
                        "effective_date"
                    ),
                    "new_effective_date": item[
                        "effective_date"
                    ],
                    "old_fingerprint": before.get(
                        "fingerprint"
                    ),
                    "new_fingerprint": item[
                        "fingerprint"
                    ],
                    "status": "review_required"
                })

            else:
                item["last_changed"] = before.get(
                    "last_changed"
                )

        current.append(item)

    review_required = bool(
        changes or old.get("review_required", False)
    )

    data = {
        "source": "법제처 국가법령정보센터",
        "source_url": "https://www.law.go.kr/",
        "last_checked": NOW,
        "last_changed": (
            NOW if changes
            else old.get("last_changed")
        ),
        "review_required": review_required,
        "count": len(current),
        "laws": current
    }

    save_json(LAWS_FILE, data)
    save_json(HISTORY_FILE, changes + history)

    print("------------------------")
    print("법령 데이터 수집 완료")
    print("수집 법령 수:", len(current))
    print("법령 변경 건수:", len(changes))
    print("검토 필요 여부:", review_required)


if __name__ == "__main__":
    main()
